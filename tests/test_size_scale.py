"""The dashboard's sizes come from one short scale, so near-identical ones do not creep back."""

import pathlib
import re

PAGE = (pathlib.Path(__file__).resolve().parents[1] / "casebroker" / "static" / "dashboard.html").read_text(encoding="utf-8")


def _sizes(prop):
    values = re.findall(rf"(?<![\w-]){prop}\s*:\s*([^;}}\"\n]+)", PAGE)
    return {float(px) for v in values for px in re.findall(r"([\d.]+)px", v)}


def test_text_sizes_and_corners_stay_on_the_scale():
    assert _sizes("font-size") <= {11, 12, 13, 17, 28}
    assert _sizes("border-radius") <= {4, 8, 999}


def test_gaps_stay_on_the_scale():
    # 2px is the hairline between the segments of the campaign bar.
    assert _sizes("gap") <= {0, 2, 4, 8, 12, 16, 24, 40}
