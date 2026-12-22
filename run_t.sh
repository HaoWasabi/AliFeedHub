cd "d:/Personal/do_an/internship/AliBot"
E2E=1 E2E_BROWSER_CHANNEL=chrome python -W ignore -m unittest tests.test_e2e_browser -v > e2e.log 2>&1 < /dev/null
echo "exit=$?" >> e2e.log
