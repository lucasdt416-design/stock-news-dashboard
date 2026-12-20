"""Reading a rendered page the way a browser sees it: the page plus the shared files it links to.

Every page loads the shared stylesheet and script from /assets/ (see _use_shared_files in
pipeline/render.py), so a test looking for shared code or styles reads them through this."""

import re
from pathlib import Path

ASSET_LINK = re.compile(r'(?:src|href)="(/assets/[^"]+)"')


def page_text(path) -> str:
    """The page's HTML followed by the text of each /assets/ file it links to."""
    path = Path(path)
    html = path.read_text(encoding="utf-8")
    linked = [(path.parent / url.lstrip("/")).read_text(encoding="utf-8") for url in ASSET_LINK.findall(html)]
    return "\n".join([html, *linked])
