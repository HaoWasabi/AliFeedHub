cd "d:/Personal/do_an/internship/AliBot"
for V in 3.11 3.12 3.13; do
  VENV="$TEMP/alibot-ci-$V"
  rm -rf "$VENV"
  uv venv --python "$V" "$VENV" > /dev/null 2>&1
  PY="$VENV/Scripts/python.exe"
  echo "######## $("$PY" --version 2>&1)"
  uv pip install --python "$PY" -r requirements.txt > "m_install_$V.log" 2>&1; echo "install_exit=$?"
  "$PY" src/web/extract_messages.py > /dev/null 2>&1; echo "translations_exit=$?"
  "$PY" -m compileall -q src tests > /dev/null 2>&1; echo "compile_exit=$?"
  "$PY" -W ignore -m unittest discover -s tests -t . > "m_suite_$V.log" 2>&1 < /dev/null; echo "suite_exit=$?"
  grep -a -E "^Ran |^(OK|FAILED)" "m_suite_$V.log"
done
echo MATRIX_DONE
