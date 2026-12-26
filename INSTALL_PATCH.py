"""Apply the Find Me Images integration to an extracted Denmart project copy.
Run from the project root: python INSTALL_PATCH.py
It only adds the feature files and inserts one blueprint registration + one nav link.
"""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent

def copy(rel):
    src = ROOT / rel
    dst = Path(rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)

for rel in ["routes/find_images.py", "templates/admin/find_me_images.html", "static/js/find-me-images.js", "static/css/find-me-images.css"]:
    copy(rel)

app = Path("app.py")
s = app.read_text(encoding="utf-8")
if "from routes.find_images import bp as find_images_bp" not in s:
    anchor = "from routes.advertising import bp as advertising_bp"
    if anchor not in s: raise SystemExit("Could not locate advertising blueprint import in app.py; no app.py changes made.")
    s = s.replace(anchor, anchor + "\n    from routes.find_images import bp as find_images_bp", 1)
    anchor2 = "app.register_blueprint(advertising_bp)"
    if anchor2 not in s: raise SystemExit("Could not locate advertising blueprint registration; no app.py changes made.")
    s = s.replace(anchor2, anchor2 + "\n    app.register_blueprint(find_images_bp)", 1)
    app.write_text(s, encoding="utf-8")

nav = Path("templates/admin/_nav.html")
s = nav.read_text(encoding="utf-8")
link = '<a class="{% if request.path.startswith(\'/control/find-me-images\') %}active{% endif %}" href="/control/find-me-images">Find Me Images</a>'
if "/control/find-me-images" not in s:
    anchor = '<a class="{% if request.path.startswith(\'/control/catalogue/photo-recovery\') %}active{% endif %}" href="/control/catalogue/photo-recovery">Catalogue photo recovery</a>'
    if anchor not in s: raise SystemExit("Could not locate catalogue navigation anchor; feature files copied, but nav integration needs manual placement.")
    s = s.replace(anchor, anchor + link, 1)
    nav.write_text(s, encoding="utf-8")
print("Find Me Images patch installed. No database tables or catalogue records were changed.")
