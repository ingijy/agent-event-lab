"""Make a self-contained, offline reader from audited records. Never launches a model."""
import json
from hashlib import sha256
from detail import HERE, project_all, require

TEMPLATE = HERE / 'reader.html.in'
TARGET = HERE / '值班回放.html'
def build(data=None):
    if data is None:
        data = project_all()
    # Protect the HTML parser as well as the JS reader. No fetches, local files or network.
    data = json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    safe = data.replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    page = TEMPLATE.read_text(encoding='utf8')
    require(page.count('/*DATA*/') == 1, 'missing placeholder')
    return page.replace('/*DATA*/',safe).encode('utf8')

def check(data=None):
    expected = build(data)
    require(TARGET.read_bytes() == expected, 'reader differs from evidence')
    return sha256(expected).hexdigest()
