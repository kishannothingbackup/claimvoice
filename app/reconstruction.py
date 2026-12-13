"""Accident reconstruction: narrative -> scene type -> SVG diagram.

Deterministic and dependency-free. The diagram is a schematic built only
from what the caller actually said (narrative + captured fields); when the
narrative gives no geometry it falls back to a generic layout and says so.
It never asserts fault: labels describe positions, not blame.
"""
from __future__ import annotations

import html
import re

DISCLAIMER = "Schematic reconstruction from the caller's account — not to scale, fault not determined."

# Cue patterns: English + Hinglish + romanised Malayalam, as callers speak.
_CUES = [
    ("hit_and_run", r"hit and run|hit-and-run|ran away|drove away|fled|"
     r"bhaag gaya|bhag gaya|odipoyi|nirthade poyi|did not stop|didn't stop"),
    ("parked_hit", r"\bparked\b|parking|park cheyth|park kiya|stationary|"
     r"was standing|nilkkukayayirunnu"),
    ("head_on", r"head[- ]on|opposite direction|oncoming|saamne se|samne se|"
     r"munnil ninnum|ethir disha|came from the front|front se takkar"),
    ("rear_struck", r"hit (me |us )?from behind|from behind|rear[- ]end|"
     r"peeche se|piche se|pinnil ninnum|pinnil idich|back side.*hit|"
     r"hit my (car'?s )?rear|rammed from behind"),
    ("rear_into_other", r"i hit (the|a|that) (car|vehicle|auto|bike|truck)|"
     r"hit the (car|vehicle) in front|ran into the back|"
     r"maine.*takkar|njan.*idichu|brake.*could ?n[o']t stop"),
    ("side_left", r"left side|left[- ]side|baayein|bayein|idathu|"
     r"hit (me )?on the left|from the left"),
    ("side_right", r"right side|right[- ]side|daayein|dayein|valathu|"
     r"hit (me )?on the right|from the right"),
    ("side_impact", r"side se|side[- ]impact|t[- ]bone|side il idich|"
     r"hit (me )?from the side|sideways"),
    ("reversing", r"revers(e|ing)|peeche kar|reverse cheyth"),
    ("single_vehicle", r"\bdivider\b|\bpole\b|\btree\b|\bwall\b|"
     r"hit (a|the) (divider|pole|tree|wall|barrier)|skidded|"
     r"lost control|marathil idich|kambiyil"),
    ("junction", r"\bsignal\b|\bjunction\b|\bcrossing\b|intersection|"
     r"chowk|circle|roundabout|turning|u[- ]turn"),
]
_VEHICLE_WORDS = [
    ("truck", r"\btruck\b|\blorry\b"), ("bus", r"\bbus\b"),
    ("auto-rickshaw", r"\bauto\b|rickshaw"), ("motorcycle", r"\bbike\b|motorcycle|scooter"),
    ("car", r"\bcar\b|\bgaadi\b|\bvandi\b"),
]

LABELS = {
    "rear_struck": "Rear-end collision — struck from behind",
    "rear_into_other": "Rear-end collision — front impact",
    "side_left": "Side impact — left side",
    "side_right": "Side impact — right side",
    "side_impact": "Side impact",
    "head_on": "Head-on collision",
    "parked_hit": "Parked vehicle struck",
    "single_vehicle": "Single-vehicle impact",
    "reversing": "Reversing impact",
    "junction": "Junction / signal collision",
    "generic": "Collision — geometry not described",
}


def _fields(claim: dict) -> dict:
    if not isinstance(claim, dict):
        return {}
    nested = claim.get("fields")
    out = dict(nested) if isinstance(nested, dict) else {}
    for k, v in claim.items():
        if k not in ("fields",) and v not in (None, "", []):
            out.setdefault(k, v)
    return out


def parse_scene(claim: dict | None, narrative: str = "") -> dict:
    f = _fields(claim or {})
    text = " ".join(str(x) for x in [
        narrative,
        (claim or {}).get("narrative", "") if isinstance(claim, dict) else "",
        " ".join((claim or {}).get("transcript_log") or [])
        if isinstance(claim, dict) else "",
    ]).lower()
    parts = [str(p).lower() for p in (f.get("damaged_parts") or [])]
    parts_text = " ".join(parts)
    third = f.get("third_party")
    third_involved = bool(
        third is True or (isinstance(third, str) and third.lower().startswith("yes"))
        or f.get("third_party_vehicle_registration"))
    if isinstance(third, str) and third.lower() == "no":
        third_involved = False

    hits = [name for name, pat in _CUES if re.search(pat, text)]
    hit_and_run = "hit_and_run" in hits
    scene_type, basis = "generic", "fallback"
    for name in ("parked_hit", "head_on", "rear_struck", "rear_into_other",
                 "side_left", "side_right", "side_impact", "reversing",
                 "single_vehicle", "junction"):
        if name in hits:
            scene_type, basis = name, "narrative"
            break
    if scene_type == "generic":
        # Infer cautiously from damage alone.
        if "rear" in parts_text and third_involved:
            scene_type, basis = "rear_struck", "damage"
        elif ("left" in parts_text or "door" in parts_text
              or "mirror" in parts_text) and third_involved:
            scene_type, basis = "side_left", "damage"
        elif not third_involved and parts:
            scene_type, basis = "single_vehicle", "damage"
        elif third_involved and ("front" in parts_text or "headlight" in parts_text):
            scene_type, basis = "junction", "damage"
    if scene_type == "single_vehicle":
        third_involved = False
    other_kind = next((k for k, pat in _VEHICLE_WORDS
                       if re.search(pat, text)), "vehicle")
    obstacle = next((w for w in ("divider", "pole", "tree", "wall", "barrier")
                     if w in text), "roadside obstacle")
    confidence = {"narrative": "described", "damage": "inferred from damage",
                  "fallback": "generic — geometry not described"}[basis]
    scene = {
        "type": scene_type,
        "label": LABELS[scene_type] + (" · hit-and-run" if hit_and_run else ""),
        "hit_and_run": hit_and_run,
        "confidence": confidence,
        "basis": basis,
        "location": f.get("location") or None,
        "datetime": f.get("incident_datetime") or None,
        "damaged_parts": parts,
        "anyone_hurt": f.get("anyone_hurt"),
        "vehicles": [
            {"role": "own", "label": "Your vehicle",
             "plate": f.get("vehicle_number") or None},
        ] + ([{"role": "other", "label": f"Other {other_kind}",
               "plate": f.get("third_party_vehicle_registration") or None}]
             if third_involved else []),
        "obstacle": obstacle if scene_type == "single_vehicle" else None,
        "disclaimer": DISCLAIMER,
    }
    scene["layout"] = _layout(scene)
    scene["timeline"] = _timeline(scene)
    return scene


def _layout(scene: dict) -> dict:
    """Top-down layout in a 640x360 box. Vehicle angle: 0 = facing right."""
    t = scene["type"]
    own = {"role": "own", "x": 380, "y": 180, "angle": 0}
    other = {"role": "other", "x": 215, "y": 180, "angle": 0}
    impact = {"x": 298, "y": 180}
    obstacle = None
    if t == "rear_into_other":
        own, other = ({"role": "own", "x": 215, "y": 180, "angle": 0},
                      {"role": "other", "x": 380, "y": 180, "angle": 0})
    elif t in ("side_left", "side_impact", "junction"):
        own = {"role": "own", "x": 350, "y": 215, "angle": 0}
        other = {"role": "other", "x": 350, "y": 95, "angle": 90}
        impact = {"x": 350, "y": 168}
    elif t == "side_right":
        own = {"role": "own", "x": 350, "y": 145, "angle": 0}
        other = {"role": "other", "x": 350, "y": 265, "angle": -90}
        impact = {"x": 350, "y": 192}
    elif t == "head_on":
        own = {"role": "own", "x": 215, "y": 205, "angle": 0}
        other = {"role": "other", "x": 425, "y": 155, "angle": 180}
        impact = {"x": 320, "y": 180}
    elif t == "parked_hit":
        own = {"role": "own", "x": 400, "y": 105, "angle": 0, "parked": True}
        other = {"role": "other", "x": 255, "y": 150, "angle": -18}
        impact = {"x": 332, "y": 122}
    elif t == "reversing":
        own = {"role": "own", "x": 300, "y": 180, "angle": 0}
        other = {"role": "other", "x": 165, "y": 180, "angle": 0}
        impact = {"x": 232, "y": 180}
    elif t == "single_vehicle":
        own = {"role": "own", "x": 300, "y": 200, "angle": -22}
        other = None
        obstacle = {"x": 415, "y": 140, "label": scene.get("obstacle") or "obstacle"}
        impact = {"x": 392, "y": 152}
    elif t == "generic":
        own = {"role": "own", "x": 350, "y": 200, "angle": 0}
        other = ({"role": "other", "x": 235, "y": 130, "angle": 35}
                 if len(scene["vehicles"]) > 1 else None)
        impact = {"x": 300, "y": 172}
    vehicles = [own] + ([other] if other else [])
    for v in vehicles:
        meta = next((m for m in scene["vehicles"] if m["role"] == v["role"]), {})
        v["label"] = meta.get("label", v["role"])
        v["plate"] = meta.get("plate")
        v["fled"] = bool(scene["hit_and_run"] and v["role"] == "other")
    return {"width": 640, "height": 360, "vehicles": vehicles,
            "impact": impact, "obstacle": obstacle,
            "cross_road": t in ("side_left", "side_right", "side_impact", "junction")}


def _timeline(scene: dict) -> list[dict]:
    loc = scene["location"] or "the reported location"
    when = scene["datetime"] or "the reported time"
    dmg = ", ".join(scene["damaged_parts"]) or "damage as reported"
    before = {
        "rear_struck": "Your vehicle was travelling ahead; the other vehicle was behind it.",
        "rear_into_other": "Your vehicle was travelling behind the other vehicle.",
        "head_on": "Both vehicles were travelling towards each other.",
        "parked_hit": "Your vehicle was parked.",
        "single_vehicle": f"Your vehicle was travelling near {loc}.",
        "reversing": "Your vehicle was reversing.",
    }.get(scene["type"], f"Vehicles were moving near {loc}.")
    after = ("The other vehicle left the scene (hit-and-run as reported)."
             if scene["hit_and_run"] else
             "Vehicles stopped at the scene; claim reported to Dhwani.")
    if scene["anyone_hurt"]:
        after = "Injury reported — medical help / 112 first, then the claim."
    return [
        {"stage": "Before", "text": before},
        {"stage": "Impact", "text": f"{scene['label']} at {loc}, {when}. Damage: {dmg}."},
        {"stage": "After", "text": after},
    ]


def _vehicle_svg(v: dict, damaged: bool) -> str:
    fill = "#1E7E5C" if v["role"] == "own" else "#8A6D3B"
    dash = ' stroke-dasharray="6 4"' if v.get("fled") else ""
    label = html.escape(v["label"] + (f" · {v['plate']}" if v.get("plate") else ""))
    dmg = ('<rect x="-58" y="-27" width="10" height="54" rx="4" fill="#C0392B" opacity="0.85"/>'
           if damaged and v["role"] == "own" else "")
    arrow = "" if v.get("parked") else (
        '<path d="M62 0 L86 0 M78 -6 L88 0 L78 6" stroke="#334155" '
        'stroke-width="3" fill="none" stroke-linecap="round"/>')
    if v.get("fled"):
        arrow = ('<path d="M62 0 L104 0 M94 -7 L106 0 L94 7" stroke="#C0392B" '
                 'stroke-width="3.5" fill="none" stroke-linecap="round"/>')
    return (
        f'<g transform="translate({v["x"]} {v["y"]}) rotate({v["angle"]})">'
        f'<rect x="-55" y="-26" width="110" height="52" rx="14" fill="{fill}" '
        f'stroke="#0F3D2E" stroke-width="2"{dash}/>'
        '<rect x="-18" y="-20" width="42" height="40" rx="9" fill="#DCEAE2" opacity="0.92"/>'
        '<circle cx="-34" cy="-27" r="7" fill="#1F2937"/><circle cx="34" cy="-27" r="7" fill="#1F2937"/>'
        '<circle cx="-34" cy="27" r="7" fill="#1F2937"/><circle cx="34" cy="27" r="7" fill="#1F2937"/>'
        '<circle cx="52" cy="-15" r="4" fill="#FDE68A"/><circle cx="52" cy="15" r="4" fill="#FDE68A"/>'
        f'{dmg}{arrow}</g>'
        f'<text x="{v["x"]}" y="{v["y"] + 52}" text-anchor="middle" '
        f'font-family="sans-serif" font-size="14" font-weight="600" '
        f'fill="#1F2937">{label}</text>')


def render_svg(scene: dict) -> str:
    lay = scene["layout"]
    road = ('<rect x="0" y="105" width="640" height="150" fill="#E5E7EB"/>'
            '<line x1="0" y1="180" x2="640" y2="180" stroke="#9CA3AF" '
            'stroke-width="3" stroke-dasharray="22 16"/>')
    if lay["cross_road"]:
        road += ('<rect x="275" y="0" width="150" height="360" fill="#E5E7EB"/>'
                 '<line x1="350" y1="0" x2="350" y2="360" stroke="#9CA3AF" '
                 'stroke-width="3" stroke-dasharray="22 16"/>')
    obs = ""
    if lay.get("obstacle"):
        o = lay["obstacle"]
        obs = (f'<rect x="{o["x"] - 16}" y="{o["y"] - 46}" width="32" height="92" '
               f'rx="6" fill="#6B7280"/><text x="{o["x"]}" y="{o["y"] + 68}" '
               f'text-anchor="middle" font-family="sans-serif" font-size="14" '
               f'font-weight="600" fill="#1F2937">{html.escape(o["label"])}</text>')
    ix, iy = lay["impact"]["x"], lay["impact"]["y"]
    burst = "".join(
        f'<line x1="{ix}" y1="{iy}" x2="{ix + dx}" y2="{iy + dy}" '
        f'stroke="#C0392B" stroke-width="3.5" stroke-linecap="round"/>'
        for dx, dy in [(0, -26), (18, -18), (26, 0), (18, 18), (0, 26),
                       (-18, 18), (-26, 0), (-18, -18)])
    vehicles = "".join(_vehicle_svg(v, bool(scene["damaged_parts"]))
                       for v in lay["vehicles"])
    title = html.escape(scene["label"])
    loc = html.escape(scene["location"] or "")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" '
        'role="img" aria-label="' + title + '. ' + html.escape(DISCLAIMER) + '">'
        f'<title>{title}</title><rect width="640" height="360" fill="#F4F7F5"/>'
        f'{road}{obs}{vehicles}{burst}'
        f'<circle cx="{ix}" cy="{iy}" r="7" fill="#C0392B" stroke="#fff" stroke-width="2"/>'
        f'<text x="320" y="34" text-anchor="middle" font-family="sans-serif" '
        f'font-size="19" font-weight="700" fill="#0F3D2E">{title}</text>'
        + (f'<text x="320" y="58" text-anchor="middle" font-family="sans-serif" '
           f'font-size="14" fill="#475569">{loc}</text>' if loc else "")
        + '<text x="320" y="342" text-anchor="middle" font-family="sans-serif" '
          'font-size="12.5" fill="#64748B">Schematic — not to scale · '
          'fault not determined</text></svg>')


def reconstruction(claim: dict | None, narrative: str = "") -> dict:
    scene = parse_scene(claim, narrative)
    return {**scene, "svg": render_svg(scene)}
