"""TEMPORARY: install ap_measure. argv: out folder, then cov / nofsync."""
import json, shutil, site, sys
from pathlib import Path
here, out = Path(__file__).resolve().parent, Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
packages = Path([p for p in site.getsitepackages() if p.endswith('site-packages')][0])
shutil.copy(here / 'ap_measure.py', packages)
(packages / 'ap_measure.json').write_text(json.dumps({'out': str(out), 'rc': str(here / 'rc'),
    'cov': 'cov' in sys.argv, 'nofsync': 'nofsync' in sys.argv}))
(packages / 'ap_measure.pth').write_text('import ap_measure\n')
