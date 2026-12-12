"""Disposable loopback smoke test. Run via python -m scripts.preview_workbench OUT."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from unittest.mock import Mock
from urllib.parse import urlencode

out = Path(sys.argv[1]).absolute()
out.mkdir(mode=0o700, exist_ok=True)
a, b = secrets.token_hex(6), secrets.token_hex(6)
with tempfile.TemporaryDirectory() as home:
    # Keep ambient WebUI, profile and provider settings out of the fixture.
    for key in list(os.environ):
        if key not in {"PATH", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH", "LANG", "PYTHONDONTWRITEBYTECODE"}:
            del os.environ[key]
    root = Path(home) / "state"
    os.environ.update(HOME=home, HERMES_HOME=home + "/.hermes", HERMES_WEBUI_STATE_DIR=str(root),
                      HERMES_WORKBENCH_SESSION=a, HERMES_WORKBENCH_PROFILE="default")
    os.environ["HERMES_WEBUI_PASSWORD"] = secrets.token_hex(32)
    import server
    from api import auth, web_push
    from api.models import Session

    (root / "sessions").mkdir(parents=True, exist_ok=True)
    for sid, subject in [(a, "Reading group"), (b, "Other conversation")]:
        session = Session(session_id=sid, profile="default", title=subject, workspace=home,
                          messages=[{"role": "user", "content": "Can we move the reading group to Thursday?" if sid == a else "Another topic"},
                                    {"role": "assistant", "content": "Thursday works for the library. Should I reserve the room for 7 or 8 pm?" if sid == a else "Ready."}])
        session.save()

    def update(active):
        data = dict(attention=["Choose a start time: 7 or 8 pm?"], active=[active], held=["Send invitations after the room is booked."])
        subprocess.run([sys.executable, "-m", "api.workbench", "--session", a, "--profile", "default"],
                       input=json.dumps(data), text=True, check=True)

    update("Checking room availability.")
    pushes = Mock()
    web_push.PushStore.enqueue = pushes
    httpd = server.QuietHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    endpoint = url + "/api/workbench?session_id="
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for mobile in [False, True]:
            ctx = browser.new_context(viewport={"width":390 if mobile else 1440,"height":844 if mobile else 900},
                                      is_mobile=mobile, has_touch=mobile)
            assert ctx.request.get(endpoint+a, max_redirects=0).status in (401,403,302)
            ctx.add_cookies([dict(url=url, name="hermes_session", value=auth.create_session(auth_type="password"))])
            res = ctx.request.get(endpoint+a)
            assert res.json()["panel"] and "no-store" in res.headers["cache-control"]
            assert not ctx.request.get(endpoint+b).json()["panel"]
            page = ctx.new_page()
            page.set_default_timeout(9000)
            errors = []
            page.on("pageerror", lambda error, errors=errors: errors.append(str(error)[:140]))
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/") else route.abort())
            page.goto(url+"/session/"+a)
            if not mobile:
                page.get_by_text("Skip setup", exact=True).click()
            page.wait_for_timeout(800)
            assert page.locator("#btnMic").is_visible() and page.locator("#btnAttach").is_visible()
            assert page.locator("#approvalCard").count() == 1
            assert page.evaluate("document.querySelector('#msg').getBoundingClientRect().left >= 0")
            assert page.evaluate("document.querySelector('#msg').getBoundingClientRect().right <= innerWidth")
            if mobile:
                page.screenshot(path=out/"phone.png")
                page.click("#wbToggle")
            page.wait_for_selector("#wbPanel[open]")
            assert page.locator("#msgInner").inner_text().count("Thursday") >= 2
            before = page.evaluate("JSON.stringify(S.messages)")
            text = "Room confirmed for either time." if not mobile else "The library can hold the room until noon."
            if not mobile:
                page.fill("#msg", "Draft stays here")
            source = root / "sessions" / (a + ".json")
            messages = json.loads(source.read_bytes())["messages"]
            update(text)
            page.get_by_text(text, exact=True).wait_for()
            assert before == page.evaluate("JSON.stringify(S.messages)")
            assert messages == json.loads(source.read_bytes())["messages"]
            pushes.assert_not_called()
            if not mobile:
                assert page.input_value("#msg") == "Draft stays here"
                page.fill("#msg", "")
                chat, panel = (page.locator(x).bounding_box() for x in ("#messages", "#wbPanel"))
                assert chat["x"] + chat["width"] <= panel["x"] + 1
            page.screenshot(path=out/("drawer.png" if mobile else "desktop.png"))
            page.click("#wbPanel button")
            assert page.locator("#msg").is_visible() and not page.locator("#wbPanel").is_visible()
            page.screenshot(path=out/("closed.png" if mobile else "ordinary.png"))
            page.click("#wbToggle")
            delayed = []
            page.route(endpoint + a, lambda route, request, delayed=delayed: delayed.append(route))
            with page.expect_request(endpoint + a):
                page.wait_for_timeout(4000)
            assert len(delayed) == 1
            stale = delayed[0].fetch()
            assert stale.json()["panel"]
            page.evaluate("sid => loadSession(sid)", b)
            delayed[0].fulfill(response=stale)
            page.unroute(endpoint + a)
            page.wait_for_timeout(300)
            page.locator("#wbPanel div:empty").wait_for(state="attached")
            assert not page.locator("#wbToggle").is_visible()
            page.evaluate("sid => loadSession(sid)", a)
            page.wait_for_selector("#wbToggle" if mobile else "#wbPanel[open]")
            # A missing projection fails back to the actual, usable chat.
            (root / "workbench.json").unlink()
            page.locator("#wbPanel div:empty").wait_for(state="attached")
            assert page.locator("#msg").is_visible() and not page.locator("#wbToggle").is_visible()
            update("Ready for next check.")
            for name in (["phone", "drawer"] if mobile else ["desktop", "ordinary"]):
                file = out / (name + ".png")
                copy = Path(home) / ".hermes" / file.name
                copy.parent.mkdir(exist_ok=True)
                copy.write_bytes(file.read_bytes())
                media = url + "/api/media?" + urlencode(dict(path=str(copy), session_id=a))
                response = ctx.request.get(media)
                assert response.ok and response.body() == file.read_bytes(), response.status
            assert not errors, errors
            ctx.close()
            print("PASS", "mobile" if mobile else "desktop")
        browser.close()
    httpd.shutdown()
