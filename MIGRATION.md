# HVAC icon system

30 original line-based SVG icons are packaged in `hvac_icons/assets/`. They
use `currentColor` and Qt's `QSvgRenderer` for crisp rendering without an
additional runtime dependency.

```python
from hvac_icons import icons
button.setIcon(icons.icon("calculate", role="on_primary"))
header = icons.icon_label("airflow", "External Static Pressure Calculator")
icons.set_status_label(status_label, "warning", "Check the pressure input")
```

Colour roles: `default`, `accent`, `on_primary`, `muted`.
Status kinds: `info`, `success`, `warning`, `error`.

The ESP dialog is integrated: airflow heading, Presets and Detailed tabs,
and Calculate, Apply, Cancel buttons use the new SVGs. Its QTextEdit result
breakdown remains plain text because setPlainText does not render images;
use a separate QLabel with set_status_label or rich text with setHtml.

Setuptools includes the SVGs as hvac_icons package data. The loader uses
importlib.resources, so installed wheels and source checkouts both work.

Run `QT_QPA_PLATFORM=offscreen pytest -q tests/test_hvac_icons.py`.
