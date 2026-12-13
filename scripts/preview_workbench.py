"""Disposable loopback smoke test. Run via python -m scripts.preview_workbench OUT."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright
from unittest.mock import Mock
from urllib.parse import urlencode

items_cli = None
if "--items" in sys.argv:
    flag = sys.argv.index("--items")
    items_cli = Path(sys.argv[flag + 1])
    if not items_cli.is_absolute():
        raise ValueError("Use an absolute Items CLI path")
    del sys.argv[flag:flag + 2]
long_history = "--history" in sys.argv
if long_history:
    sys.argv.remove("--history")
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
        if (long_history or items_cli) and sid == a:
            session.messages = [dict(role="assistant" if i % 2 else "user",
                                     content=f"Line {i} example " + "more words " * 12) for i in range(240)]
        session.save()

    if items_cli:
        store = Path(home) / "items"
        store.mkdir(mode=0o700)
        os.environ.update(HERMES_ITEMS_BINARY=str(items_cli), HERMES_ITEMS_STORE=str(store))

        def items(op, binary=items_cli, **args):
            result = subprocess.run([binary, "items", "--store", store],
                                    input=json.dumps(dict(op=op, **args)), text=True,
                                    stdout=subprocess.PIPE, check=True, timeout=5)
            return json.loads(result.stdout)

        items("init")
        parent = items("create_item", title="Synthetic program")["id"]
        child = items("create_item", title="Reading group", parent_id=parent)["id"]
        leaf = items("create_item", title="Room booking", parent_id=child)["id"]
        related = items("create_item", title="Library calendar")["id"]
        evidence = items("add_event", source="fixture:minutes", source_actor="Fixture librarian",
                         source_timestamp="2020-01-01T12:00:00Z", body="<b>Synthetic evidence</b>",
                         item_ids=[leaf, related])["id"]
        for prior, body in enumerate(["Old plan", "Current room plan"]):
            items("revise_brief", item_id=leaf, prior_revision=prior, actor="Fixture editor",
                  source_event_id=evidence, body=body)

    def update(active):
        data = dict(attention=["Choose a start time: 7 or 8 pm?"], active=[active], held=["Send invitations after the room is booked."])
        subprocess.run([sys.executable, "-m", "api.workbench", "--session", a, "--profile", "default"],
                       input=json.dumps(data), text=True, check=True)

    if not items_cli:
        update("Checking room availability.")
    def publish_topics(summary):
        owner = json.loads((root / "sessions" / (a + ".json")).read_bytes())
        topic = dict(id="group", title="Reading group time", state="Active", summary=summary,
                     projects=["Events / Library", "Community / Books"], request="Arrange a time",
                     approved="Check availability", proposed="Reserve room", work=["Choose time"],
                     evidence=["<b>Room free</b>"], links=["https://example.org/"], messages=[0])
        later = dict(topic, id="venue", title="Venue", state="Deferred", messages=[0, 1])
        if long_history:
            topic["messages"] = [0, 239]
            later["messages"] = list(range(210, 224)) if summary == "Expanded" else [238]
        payload = dict(session_id=a, profile="default", created_at=owner["created_at"],
                       updated_at=time.time(), topics=[topic, later], projects=[
                           dict(id="events", path="Events", summary="Public meetings", request="Plan events",
                                approved="Budget", proposed="Calendar", work=["Schedule"], evidence=["Minutes"]),
                           dict(id="library", path="Events / Library", summary="Library program", request="Read",
                                approved="Books", proposed="Talk", work=["Invite"], evidence=["Catalog"])])
        temp = root / "new.json"
        stamped = subprocess.run([sys.executable, "-m", "api.topics"], input=json.dumps(payload).encode(),
                                 stdout=subprocess.PIPE, check=True)
        temp.write_bytes(stamped.stdout)
        temp.chmod(0o600)
        temp.replace(root / "topics.json")

    pushes = Mock()
    web_push.PushStore.enqueue = pushes
    httpd = server.QuietHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}"
    endpoint = url + "/api/workbench?session_id="
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=sys.argv[2] if len(sys.argv) > 2 else None)
        for mobile in [False, True]:
            ctx = browser.new_context(viewport={"width":390 if mobile else 1440,"height":844 if mobile else 900},
                                      is_mobile=mobile, has_touch=mobile)
            assert ctx.request.get(endpoint+a, max_redirects=0).status in (401,403,302)
            item_url = url + "/api/workbench/items?session_id=" + a
            if items_cli:
                assert ctx.request.get(item_url, max_redirects=0).status in (401,403,302)
            ctx.add_cookies([dict(url=url, name="hermes_session", value=auth.create_session(auth_type="password"))])
            res = ctx.request.get(endpoint+a)
            assert bool(res.json()["panel"]) == (not items_cli) and "no-store" in res.headers["cache-control"]
            assert not ctx.request.get(endpoint+b).json()["panel"]
            if items_cli:
                assert ctx.request.get(item_url.replace(a, b)).status == 404
                assert ctx.request.post(item_url, data={"op": "tree"}).status in (403, 404, 405)
            page = ctx.new_page()
            page.set_default_timeout(9000)
            errors = []
            page.on("pageerror", lambda error, errors=errors: errors.append(str(error)[:140]))
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/") else route.abort())
            page.goto(url+"/session/"+a)
            if not mobile:
                page.get_by_text("Skip setup", exact=True).click()
            page.wait_for_timeout(800)
            if items_cli:
                if mobile:
                    page.set_viewport_size({"width": 320, "height": 740})
                mode = "mobile" if mobile else "desktop"
                draft = "Keep this unsent draft"
                page.locator("#msgInner .assistant-segment").first.wait_for()
                page.fill("#msg", draft)
                page.hover("#messages")
                page.mouse.wheel(0, -1200)
                page.wait_for_function("() => _messageBottomDistance() > 500 && !_scrollPinned")

                def items_anchor(page=page):
                    return page.evaluate("""() => {
                        const a = _captureMessageViewportAnchor();
                        return [a.sessionIdx, a.topOffset];
                    }""")

                page.wait_for_timeout(300)
                before = items_anchor()
                native = "JSON.stringify([S.messages, _oldestIdx, _messagesTruncated])"
                history = page.evaluate(native)
                page.screenshot(path=out/f"items-chat-{mode}.png")
                nav = page.get_by_role("navigation", name="Conversation views")
                items_button = nav.get_by_role("button", name="Items", exact=True)
                chat_button = nav.get_by_role("button", name="Chat", exact=True)

                def activate(control, mobile=mobile):
                    (control.tap if mobile else control.click)()

                activate(items_button)
                view = page.get_by_role("region", name="Items", exact=True)
                activate(view.get_by_role("button", name="Synthetic program", exact=True))
                activate(view.get_by_role("button", name="Reading group", exact=True))
                activate(view.get_by_role("button", name="Room booking", exact=True))
                current = view.get_by_role("region", name="Current Brief", exact=True)
                current.get_by_text("Corrected room plan for desktop" if mobile else "Current room plan",
                                    exact=True).wait_for()
                crumbs = view.get_by_role("navigation", name="Item path")
                assert "Synthetic program" in crumbs.inner_text() and "Reading group" in crumbs.inner_text()
                activate(crumbs.get_by_role("button", name="Reading group", exact=True))
                activate(view.get_by_role("button", name="Room booking", exact=True))
                current.get_by_role("heading", name="Current Brief").wait_for()
                page.screenshot(path=out/f"items-current-{mode}.png")
                view.get_by_text("Revision history", exact=True).click()
                view.locator("details[open]").get_by_text("Old plan", exact=True).wait_for()
                view.get_by_text("Evidence", exact=True).click()
                view.get_by_text("<b>Synthetic evidence</b>", exact=True).wait_for()
                assert not view.locator("b").count()
                assert "Fixture librarian" in view.inner_text() and "2020-01-01" in view.inner_text()
                assert view.evaluate("v => v.scrollWidth <= v.clientWidth")
                page.screenshot(path=out/f"items-brief-{mode}.png")
                corrected = f"Corrected room plan for {mode}"
                items("revise_brief", item_id=leaf, prior_revision=2 if not mobile else 3,
                      actor="Fixture editor", source_event_id=evidence, body=corrected)
                view.get_by_role("button", name="Refresh", exact=True).click()
                current.get_by_text(corrected, exact=True).wait_for()
                view.get_by_text("Evidence", exact=True).click()
                view.get_by_role("button", name="Library calendar", exact=True).click()
                view.get_by_role("heading", name="Library calendar", exact=True).wait_for()
                activate(chat_button)
                page.wait_for_timeout(500)
                after = items_anchor()
                assert after[0] == before[0] and abs(after[1] - before[1]) <= 1, (before, after)
                assert page.input_value("#msg") == draft and page.evaluate(native) == history

                publish_topics("Topics remain available")
                page.get_by_role("button", name="Topics", exact=True).click()
                page.get_by_text("Topics remain available", exact=True).wait_for()
                chat_button.click()
                (root / "topics.json").unlink()

                held = []
                page.route(item_url, lambda route, request, held=held: held.append(route))
                with page.expect_request(item_url):
                    items_button.click()
                stale = held[0].fetch()
                assert stale.ok and "no-store" in stale.headers["cache-control"]
                page.evaluate("sid => loadSession(sid)", b)
                items_button.wait_for(state="hidden")
                with page.expect_response(item_url):
                    held[0].fulfill(response=stale)
                page.locator("#msgInner").get_by_text("Another topic", exact=True).first.wait_for()
                assert page.locator("#itemView").text_content() == ""
                assert not view.count() and not errors, errors
                pushes.assert_not_called()
                ctx.close()
                print("PASS Items", mode)
                continue
            if long_history:
                if mobile:
                    page.set_viewport_size({"width": 320, "height": 740})
                page.wait_for_selector("#msgInner .assistant-segment")
                page.fill("#msg", "Keep this draft")
                def position(page=page):
                    page.wait_for_timeout(500)  # include queued scroll writers and layout
                    return page.evaluate("""() => {
                        const anchor = _captureMessageViewportAnchor();
                        return [anchor.sessionIdx, anchor.topOffset, _messageBottomDistance(), _scrollPinned];
                    }""")

                publish_topics("History")
                page.wait_for_selector("#msgInner .topicLabel")
                pinned = position()
                print("tail", mobile, pinned)
                assert pinned[2] <= 1 and pinned[3]
                page.hover("#messages")
                page.mouse.wheel(0, -1200)
                anchor = position()
                assert not anchor[3] and anchor[2] > 500
                publish_topics("Expanded")
                page.locator("#msgInner .topicLabel").nth(10).wait_for()
                expanded = position()
                print("expanded", mobile, anchor, expanded)
                assert expanded[0] == anchor[0] and abs(expanded[1] - anchor[1]) <= 1
                page.click("#topicBrowse")
                publish_topics("History")
                page.locator(".topicRow").get_by_text("History", exact=True).wait_for()
                page.click("#topicChat")
                returned = position()
                print("returned", mobile, returned)
                assert returned[0] == anchor[0] and abs(returned[1] - anchor[1]) <= 1
                page.click("#topicBrowse")
                publish_topics("Expanded")
                page.locator(".topicRow").get_by_text("Expanded", exact=True).wait_for()
                page.click("#topicChat")
                page.locator("#msgInner .topicLabel").nth(10).wait_for()
                grown = position()
                print("grown", mobile, grown)
                assert grown[0] == anchor[0] and abs(grown[1] - anchor[1]) <= 1
                page.click("#topicBrowse")
                page.click(".topicRow")
                view = page.locator("#topicView")
                view.get_by_text("Show messages", exact=True).click()
                view.get_by_text("Line 239 example", exact=False).wait_for()
                native = "JSON.stringify([S.messages, _oldestIdx, _messagesTruncated, S.session.message_count])"
                before = page.evaluate(native)
                assert page.evaluate("S.messages.length === 30 && _oldestIdx === 210 && _messagesTruncated")
                # A delayed full response must not overwrite a native edit.
                held = []
                pattern = "**/api/session?*msg_limit=all"
                page.route(pattern, lambda route, request, held=held: held.append(route))
                with page.expect_request(pattern):
                    view.get_by_text("Load older messages", exact=True).click()
                response = held[0].fetch()
                page.evaluate("S.messages.at(-1).content = 'Edited in place'")
                held[0].fulfill(response=response)
                page.unroute(pattern)
                view.get_by_text("Load older messages", exact=True).or_(
                    view.get_by_text("Retry loading history", exact=True)).wait_for()
                assert page.evaluate("S.messages.at(-1).content") == "Edited in place"
                assert "Line 0 example" not in view.inner_text()
                page.evaluate("saved => S.messages.at(-1).content = JSON.parse(saved)[0].at(-1).content", before)
                page.click("#topicChat")
                page.click("#topicBrowse")
                page.click(".topicRow")
                view.get_by_text("Show messages", exact=True).click()
                view.get_by_text("Load older messages", exact=True).click()
                view.get_by_text("Line 0 example", exact=False).wait_for()
                assert view.locator("article").count() == 2
                page.click("#topicChat")
                after_filter = position()
                assert after_filter[0] == anchor[0] and abs(after_filter[1] - anchor[1]) <= 1
                assert before == page.evaluate(native), page.evaluate("[S.messages.length, _oldestIdx]")
                page.click("#loadOlderIndicator")
                page.wait_for_selector('#msgInner [data-session-msg-idx="209"]', state="attached")
                assert page.evaluate("_oldestIdx < 210 && S.messages.length > 30")
                assert page.input_value("#msg") == "Keep this draft"
                page.click("#topicBrowse")
                page.click(".topicRow")
                view.get_by_text("Show messages", exact=True).click()
                held.clear()
                page.route(pattern, lambda route, request, held=held: held.append(route))
                with page.expect_request(pattern):
                    view.get_by_text("Load older messages", exact=True).click()
                response = held[0].fetch()
                page.evaluate("sid => loadSession(sid)", b)
                with page.expect_response(pattern):
                    held[0].fulfill(response=response)
                page.wait_for_selector("#topicBrowse", state="hidden")
                page.locator("#msgInner").get_by_text("Another topic", exact=True).first.wait_for()
                assert page.evaluate("sid => S.session.session_id === sid && S.messages.length === 2", b)
                assert not view.text_content()
                assert not errors, errors
                pushes.assert_not_called()
                (root / "topics.json").unlink()
                ctx.close()
                print("PASS history", "mobile" if mobile else "desktop")
                continue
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
            page.fill("#msg", "Keep this draft")
            publish_topics("Awaiting confirmation")
            page.click("#topicBrowse")
            view = page.locator("#topicView")
            view.get_by_text("Awaiting confirmation", exact=True).wait_for()
            assert "Venue" not in view.inner_text()
            view.get_by_label("State", exact=True).select_option("Deferred")
            assert "Venue" in view.inner_text()
            view.get_by_label("State", exact=True).select_option("All")
            view.get_by_label("Group by").select_option("Project")
            rows = view.get_by_text("Reading group time", exact=True)
            assert rows.count() == 2 and "Books" in view.inner_text()
            if mobile:
                page.set_viewport_size({"width": 320, "height": 740})
                assert view.evaluate("v => v.scrollWidth <= v.clientWidth")
                page.screenshot(path=out/"topics-narrow.png")
                page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=out/f"topics-{mobile}.png")
            view.get_by_role("button", name="Project brief: Events", exact=True).click()
            assert "Public meetings" in view.inner_text() and "Minutes" in view.inner_text()
            view.get_by_role("button", name="Events / Library", exact=True).click()
            assert "Library program" in view.inner_text() and "Catalog" in view.inner_text()
            assert rows.count() == 1 and "Venue" in view.inner_text()
            page.screenshot(path=out/f"project-{mobile}.png")
            rows.first.click()
            assert "Arrange a time" in view.inner_text()
            page.click("#topicBrowse")
            rows.last.click()
            assert "<b>Room free</b>" in view.inner_text() and not view.locator("b").count()
            assert view.locator("a").get_attribute("href") == "https://example.org/"
            publish_topics("Time chosen")
            view.get_by_text("Time chosen", exact=True).wait_for()
            page.screenshot(path=out/f"brief-{mobile}.png")
            view.get_by_text("Show messages", exact=True).click()
            view.get_by_text("Can we move", exact=False).wait_for()
            assert "Should I reserve" not in view.inner_text()
            page.click("#topicChat")
            page.locator("#msgInner .topicLabel").get_by_text("Venue", exact=True).first.wait_for()
            page.screenshot(path=out/f"labels-{mobile}.png")
            page.locator("#msgInner .topicLabel").get_by_text("Venue", exact=True).first.click()
            view.get_by_text("Should I reserve", exact=False).wait_for()
            page.evaluate("S.messages[1].content = 'Changed in place'; renderMessages()")
            view.get_by_text("Some references", exact=False).wait_for(timeout=5000)
            assert "Should I reserve" not in view.inner_text() and "Changed in place" not in view.inner_text()
            page.evaluate("rows => {S.messages = rows; renderMessages()}", json.loads(before))
            page.click("#topicChat")
            assert page.input_value("#msg") == "Keep this draft"
            assert before == page.evaluate("JSON.stringify(S.messages)")
            assert messages == json.loads(source.read_bytes())["messages"]
            pushes.assert_not_called()
            page.click("#wbToggle")
            delayed = []
            page.route(endpoint + a, lambda route, request, delayed=delayed: delayed.append(route))
            with page.expect_request(endpoint + a):
                page.wait_for_timeout(4000)
            assert len(delayed) == 1
            stale = delayed[0].fetch()
            assert stale.json()["panel"] and stale.json()["topics"]
            assert ctx.request.get(endpoint+b).json()["topics"] is None
            assert ctx.request.get(endpoint+a+"&session_id="+a).json()["topics"] is None
            page.evaluate("sid => loadSession(sid)", b)
            delayed[0].fulfill(response=stale)
            page.unroute(endpoint + a)
            page.wait_for_timeout(300)
            page.locator("#wbPanel div:empty").wait_for(state="attached")
            assert not page.locator("#wbToggle").is_visible()
            assert not page.locator("#topicBrowse").is_visible()
            (root / "topics.json").unlink()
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
