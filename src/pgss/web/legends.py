from __future__ import annotations

import copy
import math
import re
import shlex
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pgss.web.models import MapLegendSettings, utcnow

# Golden Software's documented color list, not similarly named CSS colors.
# https://surferhelp.goldensoftware.com/topics/colors.htm
SURFER_COLORS = {
    "Faded Green": (153, 204, 153),
    "Ghost Green": (204, 255, 204),
    "Chalk": (255, 255, 153),
    "Light Orange": (255, 153, 51),
    "Gold": (204, 153, 51),
    "Brown": (153, 102, 51),
    "Walnut": (102, 51, 0),
    "Ruby Red": (153, 0, 0),
    "Red": (255, 0, 0),
    "Majestic Purple": (153, 51, 204),
    "Neon Purple": (204, 51, 255),
    "Pale Yellow": (255, 255, 204),
    "Peach": (255, 153, 102),
    "Brick Red": (204, 51, 0),
    "Mint Green": (153, 255, 153),
    "Army Green": (102, 153, 102),
    "Avocado Green": (102, 153, 51),
    "Martian Green": (153, 204, 51),
    "Light Yellow": (255, 255, 102),
    "Sand": (255, 204, 153),
    "Autumn Orange": (255, 102, 51),
    "Deep Violet": (153, 0, 153),
    "Yellow": (255, 255, 0),
}


def parse_lvl(source: str) -> list[dict]:
    lines = source.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "LVL3":
        raise ValueError("Ожидается файл Surfer LVL3.")
    levels = []
    for line in lines[1:]:
        if not line.strip() or line.lstrip().startswith("'"):
            continue
        fields = shlex.split(line)
        if len(fields) != 15 or fields[8] != "Solid":
            raise ValueError("Поддерживаются сплошные заливки LVL3.")
        explicit = re.fullmatch(r"R(\d+) G(\d+) B(\d+)(?: A(\d+))?", fields[6])
        if explicit:
            rgba = tuple(int(value) for value in explicit.groups()[:3])
            alpha = int(explicit.group(4) or 255)
        else:
            rgba = SURFER_COLORS[fields[6]]
            alpha = 255
        if any(value > 255 for value in (*rgba, alpha)):
            raise ValueError("Компоненты цвета должны быть от 0 до 255.")
        levels.append(
            {
                "value": float(fields[0]),
                "color": "#" + "".join(f"{c:02x}" for c in rgba),
                "opacity": alpha / 255,
            }
        )
    return validate_levels(levels)


def validate_levels(levels: list[dict]) -> list[dict]:
    if not 2 <= len(levels) <= 40:
        raise HTTPException(422, "В шкале должно быть от 2 до 40 уровней.")
    result = []
    for level in levels:
        try:
            value, opacity = float(level["value"]), float(level.get("opacity", 1))
            color = str(level["color"]).lower()
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(
                422, "Укажите значение CPS, цвет и непрозрачность каждого уровня."
            ) from exc
        if not math.isfinite(value) or not math.isfinite(opacity) or not 0 <= opacity <= 1:
            raise HTTPException(
                422, "Уровни должны быть конечными числами, непрозрачность — от 0 до 1."
            )
        if not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise HTTPException(422, "Цвет должен быть в формате #RRGGBB.")
        if result and value <= result[-1]["value"]:
            raise HTTPException(422, "Значения уровней должны строго возрастать.")
        result.append({"value": value, "color": color, "opacity": opacity})
    return result


def builtin_legends() -> dict:
    definitions = [
        ("surfer-cps", "Общий CPS · Surfer", "total", "CPS.lvl"),
        ("surfer-cs", "Cs-137 · Surfer", "Cs-137", "Cs.lvl"),
        ("surfer-eu", "Eu-152 · Surfer", "Eu-152", "Eu.lvl"),
        ("surfer-u", "U · Surfer", "U", "U.lvl"),
        ("surfer-am-300", "Am-241 · 0–300", "Am-241", "Am0-300.lvl"),
        ("surfer-am-1500", "Am-241 · 0–1500", "Am-241", "Am0-1500.lvl"),
        ("surfer-am-300000", "Am-241 · 0–300000", "Am-241", "Am0-3ккк.lvl"),
    ]
    return {
        key: {
            "id": key,
            "name": name,
            "layer": layer,
            "levels": parse_lvl(
                (Path(__file__).with_name("legend_defaults") / filename).read_text(encoding="utf-8")
            ),
            "source": filename,
            "builtin": True,
        }
        for key, name, layer, filename in definitions
    }


DEFAULTS = {
    "total": "surfer-cps",
    "Cs-137": "surfer-cs",
    "Eu-152": "surfer-eu",
    "U": "surfer-u",
    "Am-241": "surfer-am-300",
}


def get_legends(db: Session) -> dict:
    row = db.get(MapLegendSettings, 1)
    presets = builtin_legends()
    config = row.configuration if row else {}
    presets.update(config.get("presets", {}))
    return {
        "presets": list(presets.values()),
        "defaults": {**DEFAULTS, **config.get("defaults", {})},
        "revision": row.revision if row else 0,
    }


def save_legend(
    db: Session,
    *,
    preset_id: str | None,
    name: str,
    layer: str,
    levels: list[dict],
    make_default: bool,
    revision: int,
    actor_id: str,
) -> dict:
    name, layer = name.strip(), layer.strip()
    if not name or len(name) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", layer):
        raise HTTPException(422, "Укажите название шкалы и корректный показатель.")
    normalized = validate_levels(levels)
    builtins = builtin_legends()
    if preset_id in builtins and layer != builtins[preset_id]["layer"]:
        raise HTTPException(422, "Для другого показателя сохраните шкалу как новую.")
    if preset_id and preset_id not in builtins:
        try:
            UUID(preset_id)
        except ValueError as exc:
            raise HTTPException(422, "Некорректный ID шкалы.") from exc
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7314852)"))
    row = db.scalar(select(MapLegendSettings).where(MapLegendSettings.id == 1).with_for_update())
    if revision != (row.revision if row else 0):
        raise HTTPException(
            409, "Шкалы уже изменены другим пользователем. Обновите список перед сохранением."
        )
    config = copy.deepcopy(row.configuration if row else {"presets": {}, "defaults": {}})
    presets = config.setdefault("presets", {})
    if preset_id and preset_id not in presets and preset_id not in builtin_legends():
        raise HTTPException(404, "Шкала не найдена.")
    if not preset_id and len(presets) >= 100:
        raise HTTPException(422, "Сохранено слишком много шкал (максимум 100).")
    key = preset_id or str(uuid4())
    for default_layer, default_key in list(config.setdefault("defaults", {}).items()):
        if default_key == key and default_layer != layer:
            del config["defaults"][default_layer]
    presets[key] = {
        "id": key,
        "name": name,
        "layer": layer,
        "levels": normalized,
        "builtin": key in builtin_legends(),
        "source": "изменено пользователем",
    }
    if make_default:
        config.setdefault("defaults", {})[layer] = key
    if row:
        row.configuration, row.revision = config, row.revision + 1
        row.updated_by, row.updated_at = actor_id, utcnow()
    else:
        db.add(MapLegendSettings(id=1, configuration=config, revision=1, updated_by=actor_id))
    db.commit()
    return {**get_legends(db), "saved_id": key}


def get_chartmap_scales(db: Session) -> dict:
    """Keep depth-chart presets separate from sector-map defaults."""
    row = db.get(MapLegendSettings, 1)
    config = row.configuration if row else {}
    return {
        "presets": list(config.get("chartmap_presets", {}).values()),
        "revision": row.revision if row else 0,
    }


def save_chartmap_scale(
    db: Session,
    *,
    preset_id: str | None,
    name: str,
    mode: str,
    levels: list[dict],
    revision: int,
    actor_id: str,
) -> dict:
    name = name.strip()
    if not name or len(name) > 100 or mode not in {"steps", "gradient"}:
        raise HTTPException(422, "Укажите название и режим шкалы ГК.")
    normalized = validate_levels(levels)
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7314852)"))
    row = db.scalar(select(MapLegendSettings).where(MapLegendSettings.id == 1).with_for_update())
    if revision != (row.revision if row else 0):
        raise HTTPException(409, "Библиотека шкал изменена. Обновите список перед сохранением.")
    config = copy.deepcopy(row.configuration if row else {})
    presets = config.setdefault("chartmap_presets", {})
    if preset_id and preset_id not in presets:
        raise HTTPException(404, "Шкала ГК не найдена.")
    if not preset_id and len(presets) >= 100:
        raise HTTPException(422, "В библиотеке ГК уже 100 шкал.")
    key = preset_id or str(uuid4())
    presets[key] = {"id": key, "name": name, "mode": mode, "levels": normalized}
    if row:
        row.configuration, row.revision = config, row.revision + 1
        row.updated_by, row.updated_at = actor_id, utcnow()
    else:
        db.add(MapLegendSettings(id=1, configuration=config, revision=1, updated_by=actor_id))
    db.commit()
    return {**get_chartmap_scales(db), "saved_id": key}
