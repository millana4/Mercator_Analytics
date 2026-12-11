# ---------- Эндпоинты аналитики ----------
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.access import subcategories, tariffs
from app.analytics import active_sets
from app.analytics.algorithms.common import format_events, log_to_pct
from app.api.auth import get_current_user
from app.api.guards import check_level_access
from app.db import repository as repo
from app.db.session import get_session
from app.niches.models import Niche
from app.users.models import User
from app.viz.charts import render_chart

# Все маршруты аналитики - только для вошедших пользователей (JWT)
router = APIRouter(prefix="/api/v1", tags=["analytics"],
                   dependencies=[Depends(get_current_user)])


def _shown_sets(category: str, geo: str, marketplace: str, level: str) -> list[str] | None:
    """Расчёты уровней сета показываются только по активному сету связки: сет в сборе
    (новый сезонный) тоже считается, но на дашборд не выходит. У ниш фильтра нет:
    их расчёты привязаны к нише, а не к сету."""
    if level == "niche":
        return None
    return active_sets.active_set_ids(category, geo, marketplace)


def _only_available(session: Session, user: User, category: str, level: str,
                    rows: list[dict]) -> list[dict]:
    """Бесплатному тарифу - только выбранные подкатегории; уровни category и item - только платным."""
    if level == "category" and not tariffs.has_feature(user.tariff, tariffs.CATEGORY_DYNAMICS):
        return []
    if level == "subcategory":
        names = subcategories.visible_names(session, user, category)
        if names is not None:
            return [r for r in rows if subcategories.display_name(r["level_key"]) in names]
    elif level == "item" and not tariffs.has_feature(user.tariff, tariffs.ALL_SUBCATEGORIES):
        return []
    return rows


@router.get("/catalog")
def catalog(session: Session = Depends(get_session)) -> list[dict]:
    """Доступные сочетания категория + гео + маркетплейс."""
    return repo.list_catalog(session)


# Уровня niche здесь нет: список ниш для дашборда отдаёт /api/v1/niches/dashboard
# с проверкой видимости, а /levels работает без авторизации.
@router.get("/levels")
def levels(category: str, geo: str, marketplace: str,
           level: str = Query("category", pattern="^(category|subcategory|item)$"),
           user: User = Depends(get_current_user),
           session: Session = Depends(get_session)) -> list[dict]:
    """Какие снепшоты этого уровня посчитаны и где данных не хватило."""
    rows = repo.list_levels(session, category=category, geo=geo,
                            marketplace=marketplace, level=level,
                            set_ids=_shown_sets(category, geo, marketplace, level))
    return _only_available(session, user, category, level, rows)


# level=niche: level_key - id ниши (из /api/v1/niches/dashboard)
@router.get("/snapshot")
def snapshot(category: str, geo: str, marketplace: str, level_key: str,
             algorithm: str = Query(..., pattern="^(EWMA|MACD)$"),
             level: str = Query("category", pattern="^(category|subcategory|item|niche)$"),
             user: User = Depends(get_current_user),
             session: Session = Depends(get_session)) -> dict:
    """Снепшот целиком: метаданные, события и кривая рынка.

    Величина и скорость отдаются и в лог-единицах (для расчётов),
    и в процентах (для отображения) - чтобы фронт не занимался пересчётом.
    """
    check_level_access(session, user, category, level, level_key)
    run = repo.latest_run(session, category=category, geo=geo, marketplace=marketplace,
                          level=level, level_key=level_key, algorithm=algorithm,
                          set_ids=_shown_sets(category, geo, marketplace, level))
    if run is None:
        raise HTTPException(404, "Снепшот не найден")

    return _snapshot_body(session, run)


def _snapshot_body(session: Session, run) -> dict:
    """Снепшот целиком: метаданные, события и кривая рынка."""
    meta = {
        "category": run.category, "geo": run.geo, "marketplace": run.marketplace,
        "level": run.level, "level_key": run.level_key, "algorithm": run.algorithm,
        "grid_point_at": run.grid_point_at, "computed_at": run.computed_at,
        "data_from": run.data_from, "data_to": run.data_to,
        "n_cards": run.n_cards, "total_quota": run.total_quota,
        "deficit_share": run.deficit_share, "scale_factor": run.scale_factor,
        "sufficient": run.sufficient, "insufficient_reason": run.insufficient_reason,
        "warning": run.warning,
    }
    if not run.sufficient:
        return {"meta": meta, "events": [], "curve": []}

    events = repo.run_events(session, run)
    curve = repo.run_curve(session, run)

    events_out = []
    for _, e in events.iterrows():
        events_out.append({
            "id": e["id"],
            "direction": e["direction"],
            "start_at": e["start_at"], "end_at": e["end_at"], "peak_at": e["peak_at"],
            "duration_days": e["duration_days"], "is_open": bool(e["is_open"]),
            "participation_pct": e["participation_pct"] * 100,
            "participation_ci": [_pct(e["participation_ci_low"]),
                                 _pct(e["participation_ci_high"])],
            "magnitude_pct": _log_pct(e["magnitude_mean_log"]),
            "magnitude_ci_pct": [_log_pct(e["magnitude_ci_low_log"]),
                                 _log_pct(e["magnitude_ci_high_log"])],
            "speed_pct_per_day": _log_pct(e["speed_mean_log"]),
            "speed_ci_pct_per_day": [_log_pct(e["speed_ci_low_log"]),
                                     _log_pct(e["speed_ci_high_log"])],
        })

    curve_out = [{"parsed_at": r["parsed_at"], "level_log": r["level_value"]}
                 for _, r in curve.iterrows()]
    return {"meta": meta, "events": events_out, "curve": curve_out}


@router.get("/snapshot/previous")
def snapshot_previous(category: str, geo: str, marketplace: str, level_key: str,
                      algorithm: str = Query(..., pattern="^(EWMA|MACD)$"),
                      level: str = Query("category", pattern="^(category|subcategory)$"),
                      user: User = Depends(get_current_user),
                      session: Session = Depends(get_session)) -> dict:
    """Прежние сезонные сеты связки: их последний расчёт (кривая и события) рядом с текущим.
    current - показываемый сет (для подписи), previous - выведенные сеты, у которых по срезу
    есть успешный расчёт, от старых к новым. Ядро недоступно или прежних сетов нет - пусто."""
    check_level_access(session, user, category, level, level_key)
    sets = active_sets.previous_sets(category, geo, marketplace)
    if sets is None:
        return {"current": None, "previous": []}
    current, retired = sets
    previous = []
    for info in retired:
        run = repo.latest_run(session, category=category, geo=geo, marketplace=marketplace,
                              level=level, level_key=level_key, algorithm=algorithm,
                              set_ids=[info["set_id"]])
        if run is None or not run.sufficient:
            continue
        previous.append({"set": info, "snapshot": _snapshot_body(session, run)})
    return {"current": current, "previous": previous}


@router.get("/chart.png")
def chart(category: str, geo: str, marketplace: str, level_key: str,
          algorithm: str = Query(..., pattern="^(EWMA|MACD)$"),
          level: str = Query("category", pattern="^(category|subcategory|item|niche)$"),
          user: User = Depends(get_current_user),
          session: Session = Depends(get_session)) -> Response:
    """PNG для отчёта и отладки. Основной формат для фронта - /snapshot."""
    check_level_access(session, user, category, level, level_key)
    run = repo.latest_run(session, category=category, geo=geo, marketplace=marketplace,
                          level=level, level_key=level_key, algorithm=algorithm,
                          set_ids=_shown_sets(category, geo, marketplace, level))
    if run is None:
        raise HTTPException(404, "Снепшот не найден")

    curve = repo.run_curve(session, run)
    events = repo.run_events(session, run)
    subtitle = f"{run.algorithm}, карточек {run.n_cards}, событий {len(events)}"
    png = render_chart(curve, events, title=_chart_title(session, run), subtitle=subtitle)
    return Response(content=png, media_type="image/png")


def _chart_title(session: Session, run) -> str:
    """У ниши level_key - это id; на графике подписываем поисковым запросом."""
    if run.level == "niche":
        niche = session.get(Niche, UUID(run.level_key))
        if niche is not None and niche.search_query:
            return niche.search_query
    return run.level_key


def _pct(value) -> float | None:
    return None if value is None else value * 100


def _log_pct(value) -> float | None:
    return None if value is None else log_to_pct(value)


@router.get("/events/{event_id}/participants")
def event_participants(event_id: str, session: Session = Depends(get_session)) -> list[dict]:
    """Карточки, участвовавшие в конкретном событии."""
    return repo.list_event_participants(session, event_id)