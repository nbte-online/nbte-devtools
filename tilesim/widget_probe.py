#!/usr/bin/env python3
"""widget_probe - show a stock pad widget with test content in the emulator, to measure it for nbte.tilesim.

Emulator only. It borrows the Weather app's picture pad: the staged copy (packages/Weather) gets another
widgetName, column list and cell template, and is hot deployed; the app's sources are not touched. The Weather
picture tile must be on screen (apps/weather/tools/tile_review.py bring).

  widget_probe.py show WIDGET Key:Type,Key:Type... CELLS   Type: String, Asset or Boolean; CELLS as picture_pad_cells
                                                           in apps/weather/res/weather.conf ("@icon|{place}|@true")
  widget_probe.py restore                                  the app as built: stage it again and deploy

After `show`, apps/weather/tools/tile_review.py set KEY=VALUE... --out FILE.png crops the tile for a record.
The pictures of the icon kind "unknown" are fully transparent in the probe, so `set icon=unknown` with blank texts
gives the widget's clean background.
Example:  widget_probe.py show LT_Table_ID6L_MyV_Pad_VehicleTable Vehicle_Graphic:Asset "@icon"
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.path.join(ROOT, "apps", "weather")
STAGED = os.path.join(ROOT, "packages", "Weather")
PAD_MODEL = "99"
TEXT_DEFAULT = "2"                      # a String column needs an existing TextDB id as its default
IMAGES = "Weather_ALL_Images.zip"

sys.path.insert(0, os.path.join(ROOT, "sdk"))
sys.path.insert(0, os.path.join(APP, "res"))

import icons                                                                # noqa: E402
import make_db                                                              # noqa: E402
from nbte import png                                                        # noqa: E402


def stage_images_with_a_blank_kind():
    """The app's ImageDB zip with transparent pictures for the last icon kind."""
    blank_kind = len(icons.KINDS) - 1
    blank = {"%d.png" % (make_db.ICON_BASE + blank_kind): make_db.ICON_SIZE,
             "%d.png" % (make_db.TITLE_ICON_BASE + blank_kind): (make_db.TITLE_ICON_SIZE,) * 2}
    with zipfile.ZipFile(os.path.join(APP, "res", IMAGES)) as source, \
            zipfile.ZipFile(os.path.join(STAGED, IMAGES), "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            data = source.read(name)
            if name in blank:
                width, height = blank[name]
                data = png.encode(width, height, bytes(width * height * 4), mode="rgba")
            target.writestr(name, data)


def deploy():
    subprocess.run([sys.executable, os.path.join(ROOT, "installer", "nbt_dev.py"), "deploy", "Weather",
                    "--no-build", "--hot"], check=True)


def show(widget, columns, cells):
    with open(os.path.join(APP, "res", "Weather.xml"), encoding="utf-8") as source:
        views = source.read()
    lines = "".join('\n          <column key="%s" targetType="%s"%s />'
                    % (key, kind, ' defaultValue="%s"' % TEXT_DEFAULT if kind == "String" else "")
                    for key, kind in (column.split(":") for column in columns.split(",")))
    views, models = re.subn(r'(<raListModel id="%s" modelType="CustomMapping">\s*<columns>).*?(\s*</columns>)'
                            % PAD_MODEL, lambda found: found.group(1) + lines + found.group(2), views, flags=re.S)
    views, pads = re.subn(r'widgetName="[^"]*"( model="%s")' % PAD_MODEL, 'widgetName="%s"\\1' % widget, views)
    if (models, pads) != (1, 1):
        sys.exit("widget_probe: the picture pad (model %s) was not found in Weather.xml" % PAD_MODEL)
    with open(os.path.join(STAGED, "Weather.xml"), "w", encoding="utf-8") as target:
        target.write(views)
    with open(os.path.join(APP, "res", "weather.conf"), encoding="utf-8") as source:
        conf = source.read()
    with open(os.path.join(STAGED, "weather.defaults.conf"), "w", encoding="utf-8") as target:
        target.write(conf + "picture_pad_cells=%s\n" % cells)
    stage_images_with_a_blank_kind()
    deploy()


def restore():
    shutil.copy(os.path.join(APP, "res", IMAGES), os.path.join(STAGED, IMAGES))
    subprocess.run([os.path.join(APP, "build.sh")], check=True, stdout=subprocess.DEVNULL)
    deploy()


def main(argv):
    if argv[:1] == ["show"] and len(argv) == 4:
        show(*argv[1:])
    elif argv == ["restore"]:
        restore()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
