# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""One tall picture of a web page or report (the background for green_screen.py), with names and logos blurred.

  uv run page_image.py <page.html | https://...> <out.png> [--blur "Client Name" ...] [--blur-css ".brand img" ...]
                       [--hide-css ".tip" ...] [--width 540] [--height 4600] [--scale 3]

--blur      blurs every place this text appears (any case); repeat it for each name
--blur-css  blurs whatever this CSS selector matches (logos, addresses); repeat it as needed
Blurring and hiding need a local .html file (a copy is changed, never the original). A web address is captured as is.
--hide-css  removes whatever this selector matches (tooltips, pop-ups, cookie bars)
--height must be taller than the page; the picture is width x scale by height x scale pixels.
Uses the Chrome or Edge already on the computer. ALWAYS look at the whole picture before using it: a name
inside an image, or split across tags, is not caught by --blur.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INJECT = """
<style>
.vibe-blur{filter:blur(9px)!important;display:inline-block}
img.vibe-blur{filter:blur(14px)!important}
*{transition:none!important;animation:none!important}
</style>
<script>
window.addEventListener('load',()=>{
  const names=__NAMES__, css=__CSS__, hide=__HIDE__;
  if(names.length){
    const esc=names.map(n=>n.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&'));
    const re=new RegExp('('+esc.join('|')+')','i'), one=new RegExp('^(?:'+esc.join('|')+')$','i'), hits=[];
    const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
    while(w.nextNode()){const n=w.currentNode,t=n.parentNode.nodeName;
      if(t!=='SCRIPT'&&t!=='STYLE'&&re.test(n.nodeValue)) hits.push(n);}
    for(const n of hits){const f=document.createDocumentFragment();
      for(const p of n.nodeValue.split(new RegExp(re.source,'gi'))){
        if(one.test(p)){const s=document.createElement('span');s.className='vibe-blur';s.textContent=p;f.appendChild(s);}
        else f.appendChild(document.createTextNode(p));}
      n.parentNode.replaceChild(f,n);}
  }
  for(const c of hide) document.querySelectorAll(c).forEach(e=>e.style.setProperty('display','none','important'));
  for(const c of css) document.querySelectorAll(c).forEach(e=>e.classList.add('vibe-blur'));
});
</script>
"""


def browser() -> str:
    pf = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    spots = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
             "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    spots += [os.path.join(p, r) for p in pf if p for r in ("Google/Chrome/Application/chrome.exe",
                                                            "Microsoft/Edge/Application/msedge.exe")]
    spots += [shutil.which(n) or "" for n in ("google-chrome", "chromium", "chrome", "msedge")]
    found = next((s for s in spots if s and Path(s).exists()), None)
    return found or sys.exit("No Chrome or Edge found: install one of them")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page")
    ap.add_argument("out")
    ap.add_argument("--blur", action="append", default=[])
    ap.add_argument("--blur-css", action="append", default=[])
    ap.add_argument("--hide-css", action="append", default=[])
    ap.add_argument("--width", type=int, default=540)
    ap.add_argument("--height", type=int, default=4600)
    ap.add_argument("--scale", type=int, default=3)
    a = ap.parse_args()
    out, tmp = Path(a.out).resolve(), None
    if a.page.startswith(("http://", "https://")):
        if a.blur or a.blur_css or a.hide_css:
            sys.exit("Blurring and hiding need a local .html file: save the page first")
        url = a.page
    else:
        src = Path(a.page).resolve()
        inject = INJECT.replace("__NAMES__", json.dumps(a.blur)).replace("__CSS__", json.dumps(a.blur_css))
        inject = inject.replace("__HIDE__", json.dumps(a.hide_css))
        # appended at the end: works on pages with no </head> or </body>, and beside the original so its
        # relative images still load
        tmp = src.with_name(f".{src.stem}.vibe-tmp.html")
        tmp.write_text(src.read_text(encoding="utf-8") + inject, encoding="utf-8")
        url = tmp.as_uri()
    try:
        out.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
            subprocess.run([browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                            f"--user-data-dir={prof}", f"--force-device-scale-factor={a.scale}",
                            f"--window-size={a.width},{a.height}", "--virtual-time-budget=4000",
                            f"--screenshot={out}", url], capture_output=True, timeout=120)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    if not out.exists():
        sys.exit("The browser did not produce a picture")
    print(f"wrote {out} ({a.width * a.scale}x{a.height * a.scale}). Look at it before using it.")


if __name__ == "__main__":
    main()
