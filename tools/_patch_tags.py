# -*- coding: utf-8 -*-
"""把 survey 里中文 tag 换成 ASCII（cv2 不支持中文路径读图）."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "tools" / "ui_survey.py"
s = p.read_text(encoding="utf-8")
s = s.replace(
    'for fac in ("工作台", "制药台", "防具台"):\n        if fac not in cards:\n            continue',
    'FAC_TAG = {"工作台": "bullets", "制药台": "pharma", "防具台": "armor"}\n'
    '    for fac in ("工作台", "制药台", "防具台"):\n        ftag = FAC_TAG[fac]\n        if fac not in cards:\n            continue')
for a, b in [('f"survey_fac_{fac}"', 'f"survey_fac_{ftag}"'),
             ('f"survey_fac_manuf_{fac}"', 'f"survey_fac_manuf_{ftag}"'),
             ('f"survey_craft_{fac}_{steps}"', 'f"survey_craft_{ftag}_{steps}"'),
             ('f"survey_craft_scroll_{fac}_{steps}"', 'f"survey_craft_scroll_{ftag}_{steps}"'),
             ('f"survey_craft_{fac}_back1"', 'f"survey_craft_{ftag}_back1"'),
             ('f"survey_craft_{fac}_back2"', 'f"survey_craft_{ftag}_back2"'),
             ('f"craft_{fac}"', 'f"craft_{ftag}"')]:
    s = s.replace(a, b)
p.write_text(s, encoding="utf-8")
print("patched")
