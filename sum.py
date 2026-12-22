import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
text = "\n".join(l for l in text.splitlines() if '" 200 -' not in l and '" 304 -' not in l and '" 302 -' not in l)
for line in text.splitlines():
    if re.search(r"\.\.\. (ok|FAIL|ERROR)|^Ran |^OK|^FAILED|exit=", line):
        print(line[:200])
blocks = re.split(r"^={50,}$", text, flags=re.M)
for b in blocks[1:]:
    lines = [l for l in b.strip().splitlines() if l.strip()]
    print("----", lines[0][:150])
    for l in lines[-14:]:
        print("   ", l[:230])
