"""The page in the app's own window code, with real clicks: Allow and Deny reach the board, and text from agents never runs."""
import json, os, select, subprocess, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until
from test_hidden import Hidden
from test_approvals import Approvals, dialog

BUILDS = sys.platform == "darwin" and not subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], capture_output=True).returncode

@unittest.skipUnless(BUILDS, "needs Apple's command line tools")
class Window(B.Flow):
    new, up, open, tearDown = (Hidden.__dict__[n] for n in ("new", "up", "open", "tearDown"))
    file, ask, screen, waits, one, said, settled = (Approvals.__dict__[n] for n in ("file", "ask", "screen", "waits", "one", "said", "settled"))
    def setUp(self):
        os.environ["BOARD_WINDOW"] = "/nowhere"; self.addCleanup(os.environ.pop, "BOARD_WINDOW", None); Hidden.setUp(self); self.srv.kill(); self.srv.wait()
        self.program = Path(self.tmp) / "window"; root = B.APP.parent; (Path(self.tmp) / "app.json").write_text((B.APP / "app.json").read_text()); subprocess.run(["/usr/bin/xcrun", "swiftc", "-Onone", "-swift-version", "5", "-parse-as-library", "-D", "TESTING", "-o", str(self.program), str(root / "src/Dashboard.swift"), str(root / "src/Updates.swift"), str(root / "tests/window.swift")], check=True, capture_output=True, env=dict(os.environ, TMPDIR=self.tmp)); self.env["BOARD_WINDOW"] = str(self.program); self.boot()
    def stop(self):
        if hasattr(self, "w"): self.w.kill(); self.w.wait(); self.w.stdin.close(); self.w.stdout.close()
        Hidden.stop(self)
    def window(self): self.w = subprocess.Popen([str(self.program)], env=dict(self.env), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True); self.assertTrue(until(lambda: self.js("typeof state") == "object" and self.js("!!state?.projects?.length")), "the page did not load")
    def tell(self, line): self.w.stdin.write(line + "\n"); self.w.stdin.flush(); self.assertTrue(select.select([self.w.stdout], [], [], 60)[0], "The window gave no answer to: " + line[:200]); return json.loads(self.w.stdout.readline())[0]
    def js(self, code): return self.tell("js " + code)
    def ready(self, num, what): return self.js("(() => { const b = document.querySelector('[data-request$=\"-%d\"] [data-permit=%s]'); return !!b && !b.disabled })()" % (num, what))
    def click(self, num, what): self.assertTrue(until(lambda: self.ready(num, what), 5), self.js("JSON.stringify({hidden: document.hidden, lost: $('#lost').hidden, dialogs: [...document.querySelectorAll('dialog[open]')].map(d => d.id), at: document.querySelector('.request .response')?.getBoundingClientRect(), clip: $('#inboxBody').getBoundingClientRect()})")); self.assertEqual(self.tell("click " + json.dumps("[data-request$='-%d'] [data-permit=%s]" % (num, what))), "clicked")

    def test_conversation_follows_replies_until_the_reader_scrolls_up(self):
        import signal
        self.new("claude")
        post("/api/setup/done")
        self.window()
        # Pause only this test's server so a snapshot cannot replace the fixtures mid-scroll.
        self.addCleanup(self.srv.send_signal, signal.SIGCONT)
        self.srv.send_signal(signal.SIGSTOP)
        # Feed the real renderer two fixed histories. The first slides on each reply.
        self.assertEqual(self.js("""(() => {
            const p=state.projects[0], q={...p,id:p.id+1,name:"Other"};
            const talk=document.querySelector("#talk"), latest=document.querySelector("#latest");
            const row=id=>({id,created:1700000000+id,sender:"claude",recipient:"owner",kind:"tell",body:"Reply "+id});
            p.messages=Array.from({length:200},(_,i)=>row(i+1));
            q.messages=Array.from({length:20},(_,i)=>row(i+501));
            const show=project=>{state.projects=[p,q];selectProject(project.id)};
            window.chatTest={
                gap:()=>talk.scrollHeight-talk.clientHeight-talk.scrollTop,
                following:()=>Math.abs(chatTest.gap())<=1&&latest.hidden,
                position:()=>{
                    const top=talk.getBoundingClientRect().top;
                    const row=[...talk.querySelectorAll(".msg")].find(m=>m.getBoundingClientRect().bottom>top);
                    return [row.dataset.msg,row.getBoundingClientRect().top-top];
                },
                reply:(n=1)=>{
                    for(let i=0;i<n;i++){
                        p.messages.shift();
                        p.messages.push({...row(p.messages.at(-1).id+1),body:"Long reply. ".repeat(200)});
                        show(p);
                    }
                    return talk.querySelector(".msg:last-child").dataset.msg;
                },
                switchTo:other=>{show(other?q:p);return talk.querySelector(".msg:last-child").dataset.msg}
            };
            /* A rebound from past the bottom can look like a reader scrolling back
               when a reply or a resize moves the bottom during the gesture. */
            chatTest.minGap=0;
            talk.addEventListener("scroll",()=>{chatTest.minGap=Math.min(chatTest.minGap,chatTest.gap())});
            show(p);
            return [talk.scrollTop>0,chatTest.following()];
        })()""".replace("\n", " ")), [True, True])

        def follows():
            self.assertTrue(until(lambda: self.js("chatTest.following()") is True, 4), self.js("chatTest.gap()"))

        def scroll(pixels):
            # Let WebKit commit the new scroll region after a resize or transcript replacement.
            self.js("chatTest.painted=false;requestAnimationFrame(()=>requestAnimationFrame(()=>chatTest.painted=true));true")
            self.assertTrue(until(lambda: self.js("chatTest.painted") is True, 4))
            for delta, phase in [(pixels, 1), (pixels, 2), (0, 4)]:
                self.assertEqual(self.tell("wheel '#talk'|%d|%d|0" % (delta, phase)), "sent")
                time.sleep(.016)
            if pixels > 0:
                self.assertTrue(until(lambda: self.js("chatTest.gap()>50&&!document.querySelector('#latest').hidden") is True, 4))
            else:
                follows()

        # The pane shrinks and a message gets taller, without a wheel event.
        self.assertIs(self.js("""(() => {
            const t=document.querySelector("#talk"), h=t.clientHeight;
            t.parentElement.style.flex="0 0 "+(h-80)+"px";
            t.querySelector(".msg:last-child .bubble").style.paddingBottom="130px";
            return t.clientHeight<h-60;
        })()""".replace("\n", " ")), True)
        follows()
        self.assertEqual(self.js("chatTest.reply()"), "201")
        follows()
        scroll(100)
        row, offset = self.js("chatTest.position()")
        self.assertEqual(self.js("chatTest.reply(3)"), "204")
        after, y = self.js("chatTest.position()")
        self.assertEqual(after, row)
        self.assertAlmostEqual(y, offset, delta=1)
        self.assertEqual(self.tell("click '#latest'"), "clicked")
        follows()
        scroll(100)
        scroll(-200)
        self.assertEqual(self.js("chatTest.reply()"), "205")
        follows()
        self.assertGreaterEqual(self.js("chatTest.minGap"), -1)
        scroll(100)
        self.assertEqual(self.js("chatTest.switchTo(true)"), "520")
        follows()
        self.assertEqual(self.js("chatTest.switchTo(false)"), "205")
        follows()
        self.assertEqual(self.js("chatTest.reply()"), "206")
        follows()

    def test_activity_refresh_keeps_the_last_message_visible(self):
        import signal
        self.new("claude")
        post("/api/setup/done")
        self.window()
        self.addCleanup(self.srv.send_signal, signal.SIGCONT)
        self.srv.send_signal(signal.SIGSTOP)
        # A long clock beside a plan badge wraps the name. Replacing the cards
        # must not briefly enlarge the conversation while the clocks are empty.
        self.assertEqual(self.js("""(() => {
            const p=state.projects[0], agent=p.agents.claude;
            const talk=document.querySelector("#talk"), latest=document.querySelector("#latest");
            const draft=document.querySelector("#notetext");
            document.body.style.width="1250px";
            p.turn="open";
            p.roster=["claude","b","c","d","e","f","g"];
            for(const id of p.roster){
                p.agents[id]={...agent,id,label:id==="claude"?"Marigold Cypress":id,
                    usage:"sample",clock:38000,running:false,state:"listening"};
            }
            state.usage={on:true,sources:{sample:{name:"Sample",state:"ok",windows:[],text:"92%"}}};
            p.messages=[{id:501,created:1700000000,sender:"claude",kind:"tell",body:"Long reply. ".repeat(300)},
                        {id:502,created:1700000001,sender:"system",body:"Someone opened the board."}];
            selectProject(p.id);
            draft.focus({preventScroll:true});
            const last=talk.querySelector(".msg:last-child"), gap=()=>talk.scrollHeight-talk.clientHeight-talk.scrollTop;
            window.refreshTest={frames:[],done:false};
            let step=0;
            function check(){
                refreshTest.frames.push([gap(),latest.hidden,document.activeElement===draft,
                    last===talk.querySelector(".msg:last-child")]);
                if(++step===9){refreshTest.done=true;return}
                if(step%2){
                    p.agents.claude.activity="Reading "+step;
                    selectProject(p.id);
                }
                requestAnimationFrame(check);
            }
            requestAnimationFrame(check);
            return [talk.scrollTop>0,document.querySelectorAll("#clock .periods").length];
        })()""".replace("\n", " ")), [True, 7])
        self.assertTrue(until(lambda: self.js("refreshTest.done") is True, 4))
        frames = self.js("refreshTest.frames")
        for gap, hidden, focused, same in frames:
            self.assertLessEqual(abs(gap), 1, frames)
            self.assertTrue(hidden and focused and same, frames)

    def test_plan_rows_in_the_window(self):
        self.new("claude", "codex", "claude")
        post("/api/setup/done")
        self.window()
        # Real server and WebKit, fixed readings so no account or clock is needed.
        result = self.js("""(() => {
            const p=state.projects[0], g=p.agents.claude;
            g.usage="claude";
            const w={id:"weekly",label:"Weekly",level:"green",text:"92%",left:92,resets:1900000000};
            const h={...w,id:"session",label:"5-hour",level:"red",text:"0%",left:0};
            const plan={name:"Claude",unit:"percent",state:"ok",windows:[w,h]};
            state.usage={on:true,sources:{claude:plan}};
            const row=()=>{window.selectProject(p.id);return document.querySelector('#clock [data-plan="claude"]')};
            const b=row(), name=b.getAttribute("aria-label");
            const seen=[b.title===name,name.includes("Well behind"),name.includes("On pace"),
                name.split("Resets").length,[...b.querySelectorAll(".planChip")].map(e=>e.textContent)];
            b.click();
            seen.push(document.querySelectorAll("#planDetails .planRow").length);
            document.querySelector("#sheet").close();
            p.batch={number:1,name:"Notes",stage:"working",outside:[],incomplete:false,waiting:[],cards:[]};
            seen.push(row().querySelectorAll(".period").length);
            plan.windows=[w];plan.state="old";
            seen.push(row().querySelector(".old").textContent);
            plan.windows=[];plan.state="signed_out";
            seen.push(row().textContent);
            state.usage.on=false;
            return [...seen,!row()];
        })()""".replace("\n", " "))
        self.assertEqual(result, [True, True, True, 3, ["0%", "92%"], 2, 2, "◷ 92%", "Signed out ›", True])

    def test_usage_limit_on_the_board(self):
        self.new("claude", "codex", "claude")
        post("/api/setup/done")
        self.window()
        result = self.js("""(() => {
            const p=state.projects[0], g=p.agents.codex, $=s=>document.querySelector(s);
            g.state="limit"; g.limit={until:null,again:null,todo:7,to:null};
            g.can.try_again=true; g.can.remove=true; g.leaves={todos:[7],to:"claude",phase:false};
            p.todos=[{num:7,owner:g.id,title:"Fix <img> sync",status:"open"}];
            window.selectProject(p.id);
            const seen=[$(".limitStatus").textContent,$("#tasks .phaseReason").textContent,
                $("#alerts [data-limit=retry]").disabled];
            seen.push($("#alerts").textContent.includes("Choose Try again"));
            g.can.try_again=false;
            for(const reason of ["It is being tried now.", "Work is paused."]){
                g.why.try_again=reason;
                p.stop=reason==="Work is paused.";
                window.selectProject(p.id);
                const text=$("#alerts").textContent;
                seen.push(text.split(reason).length===2&&!text.includes("Choose Try again")&&$("#alerts [data-limit=retry]").disabled);
            }
            p.stop=false;
            window.selectProject(p.id);
            $("#alerts [data-limit=remove]").click();
            seen.push($(".limitTask p").textContent,!!$(".limitTask img"),document.activeElement.hasAttribute("data-close"));
            $("#sheet").close();
            g.leaving=true;
            window.selectProject(p.id);
            return [...seen,$(".limitStatus").textContent,!!$("#alerts [data-limit]")];
        })()""".replace("\n", " "))
        self.assertEqual(result, ["At its limit", "At its limit", False, True, True, True, "Fix <img> sync", False, True,
                                  "Closed · Leaving", False])

    def test_phase_cards_in_the_window(self):
        pid = self.new("claude", "codex", "claude")
        post("/api/setup/done")
        self.window()
        self.assertTrue(until(lambda: self.js("document.querySelectorAll('#clock .face').length") == 3))
        # Draw one snapshot synchronously so the next server event cannot replace it mid-check.
        result = self.js("""(() => {
            const p=state.projects[0], $=s=>document.querySelector(s);
            const card=(number,owner,state)=>({number,owner,state,seconds:65,since:null,attempt:1,reason:""});
            p.batch={number:2,name:"Offline",stage:"working",outside:["<img src=x>"],incomplete:false,waiting:["D4"],
                cards:[card(1,"codex","submitted"),card(2,"claude-2","blocked")]};
            p.todos=[{num:1,owner:"codex",status:"open",title:"Offline",note:"Checked both edits"},
                     {num:2,owner:"claude-2",status:"blocked",title:"Merge"}];
            p.decisions=[{num:4,asker:"claude-2",todo:2,question:"Keep both?",options:[]}];
            window.selectProject(p.id);
            const shown=[$("#phase").textContent,$(".phaseTask .flag").textContent,$(".phaseTask .result").textContent,
                         $(".cardtime").textContent,$(".phaseTask [data-hold]").dataset.hold,!!$(".outside img")];
            delete p.batch;
            window.selectProject(p.id);
            return [...shown,$("#phaseLine").hidden,!$(".phaseTask")];
        })()""".replace("\n", " "))
        self.assertEqual(result, ["Phase 2", "Awaiting review", "Checked both edits", "1:05", "D4", False, True, True])

    def test_internet_switch_and_settings(self):
        pid = self.new("claude")
        post("/api/setup/done")
        self.window()
        self.js("document.querySelector('#more').click()")
        self.assertIs(self.js("document.querySelector('#editWeb').checked"), False)
        self.js("document.querySelector('#editWeb').click()")
        self.assertTrue(until(lambda: every()[pid].get("internet") and self.js("!document.querySelector('#editWebKey').hidden")))
        self.js("document.querySelector('#editWebKey button').click()")
        self.assertEqual(self.js("document.querySelector('#searchKey').type"), "password")
        self.assertIn("No search key", self.js("document.querySelector('#searchDetail').textContent"))
        self.js("document.querySelector('#searchKey').value='sample';document.querySelector('#prefsClose').click()")
        self.assertTrue(until(lambda: self.js("!document.querySelector('#prefs').open")))
        self.assertFalse(self.js("document.querySelector('#searchKey')?.value"))
        self.js("document.querySelector('#editWeb').click()")
        self.assertTrue(until(lambda: not every()[pid].get("internet")))
        self.js("document.querySelector('#sheet').close();document.querySelector('#new').click()")
        self.assertIs(self.js("document.querySelector('#createWeb').checked"), False)

    def memory_request(self, action, data, **extra):
        request = json.dumps(dict(action=action, data=data, **extra))
        self.assertIs(self.js("window.memoryReply=null;window.webkit.messageHandlers.memory.postMessage(%s).then(r=>window.memoryReply=r);true" % request), True)
        self.assertTrue(until(lambda: self.js("!!window.memoryReply") is True, 8))
        return self.js("window.memoryReply")

    def test_private_memory_replies_and_limits(self):
        pid = self.new("claude")
        post("/api/setup/done")
        self.window()
        scope = dict(scope="project", project=pid)
        # Only Memory actions can cross this bridge. Page keys never choose another socket operation.
        for extra in ({"update": "stop"}, {"workspace": "add"}, {"once": "fake"}, {"answer": "allow"}):
            self.assertIs(self.memory_request("add", dict(scope, text="Do not add"), **extra)["ok"], False)
        self.assertIs(self.memory_request("other", {})["ok"], False)
        self.assertIs(self.memory_request("list", dict(scope, query="a" * 257))["ok"], False)
        self.assertEqual(self.memory_request("list", scope)["items"], [])
        for flag in (True, False):
            self.assertIs(self.memory_request("setup", {"kiroku": flag})["kiroku"], flag)
        # This exceeds the ordinary socket limit even with unescaped UTF-8.
        text = "🏔" * 950 + "\u2028</script>\u2029\"\\';window.unsafe=true;//"
        for i in range(27):
            value = str(i) + text
            self.assertEqual(self.memory_request("add", dict(scope, text=value))["item"]["text"], value)
        result = self.memory_request("list", dict(scope, limit=50))
        self.assertGreater(len(json.dumps(result, ensure_ascii=False).encode()), 100_000)
        self.assertCountEqual([m["text"] for m in result["items"]], [str(i) + text for i in range(27)])
        self.assertIs(self.js("!!window.unsafe"), False)
        self.assertEqual(self.memory_request("list", dict(scope="global"))["total"], 0)

    def test_memory_window_recovers_from_incomplete_and_oversize_replies(self):
        import socket
        pid = self.new("claude")
        post("/api/setup/done")
        # Only this test window gets a separate, scripted socket. The test server's
        # own Door and the app's normal handshake and read limits stay untouched.
        folder = Path(self.tmp) / "scripted"
        (folder / "run").mkdir(parents=True)
        self.env["BOARD_DATA"] = str(folder)
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.settimeout(6)
        listener.bind(str(folder / "run" / "answers.sock"))
        listener.listen(2)
        self.window()
        self.js("document.querySelector('#more').click();document.querySelector('#openMemory').click();true")

        def respond(reply):
            with listener.accept()[0] as conn:
                conn.settimeout(5)
                conn.sendall(json.dumps(dict(port=B.PORT, once="test")).encode() + b"\n")
                with conn.makefile("rb") as incoming:
                    message = json.loads(incoming.readline(10001))
                    if message == {"update": "started", "once": "test"}:
                        conn.sendall(b'{"ok":true}\n')
                        return respond(reply)
                    self.assertEqual(set(message), {"memory", "once"})
                    self.assertEqual(message["once"], "test")
                    self.assertEqual(message["memory"]["action"], "list")
                    self.assertEqual(message["memory"]["data"]["project"], pid)
                # A suspended read must leave WebKit able to answer a UI event.
                self.assertEqual(self.js("document.querySelector('#sheet .memoryRows').getAttribute('aria-busy')"), "true")
                conn.sendall(reply)

        def retry(words):
            self.assertTrue(until(lambda: self.js("!!document.querySelector('#sheet .memoryRows:not([aria-busy]) .memoryRetry')") is True))
            self.assertIn(words, self.js("document.querySelector('#sheet .memoryFeedback').textContent"))
            self.js("document.querySelector('#sheet .memoryRetry').click();true")

        respond(b" " * (4 * 1024 * 1024))
        retry("too large")
        respond(b'{"scope":"project"')
        retry("confirm")
        respond(json.dumps(dict(scope="project", project=pid, items=[], total=0, has_more=False, engine="native")).encode() + b"\n")
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#sheet .memoryEmpty')") is True))
        self.assertIs(self.js("document.querySelector('#sheet .memoryFeedback').hidden"), True)

    def test_memory_editor_and_separate_shared_copy(self):
        pid = self.new("claude")
        post("/api/setup/done")
        note = "Map <img src=x onerror='window.unsafe=true'> & café"
        self.window()
        self.js("window.memoryHTTP=[];const f=window.fetch;window.fetch=(u,o)=>{if(String(u).includes('memory'))window.memoryHTTP.push(u);return f(u,o)};true")
        def click(selector):
            self.assertTrue(until(lambda: self.js("!!document.querySelector(%s)?.getClientRects().length" % json.dumps(selector)) is True), selector)
            self.assertEqual(self.tell("click " + json.dumps(selector)), "clicked")
        def fill(text):
            self.assertIs(self.js("""(() => {const t=document.querySelector('#memoryText'); t.value=%s; t.dispatchEvent(new Event('input'));return true})()""" % json.dumps(text)), True)
        def words(scope):
            result = self.memory_request("list", dict(scope=scope, project=pid if scope == "project" else None))
            return [m["text"] for m in result["items"]]

        click("#more")
        click("#openMemory")
        click("#sheet [data-memory=add]")
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#memoryText')") is True))
        fill(note)
        click("#saveMemory")
        self.assertTrue(until(lambda: self.js("document.querySelector('#sheet .memoryRows article p')?.textContent") == note))
        self.assertIs(self.js("!!document.querySelector('#sheet .memoryRows img')||!!window.unsafe"), False)
        click("#sheet [data-memory=edit]")
        self.assertTrue(until(lambda: self.js("document.querySelector('#memoryText')?.value") == note))
        fill("Use walking times.")
        click("#saveMemory")
        self.assertTrue(until(lambda: words("project") == ["Use walking times."]))
        self.assertTrue(until(lambda: self.js("document.querySelector('#sheet .memoryRows article p')?.textContent") == "Use walking times."))
        click("#sheet [data-memory=share]")
        self.assertTrue(until(lambda: self.js("document.querySelector('#memoryText')?.value") == ""))
        fill("  Use short labels.  ")
        click("#saveMemory")
        self.assertTrue(until(lambda: self.js("document.querySelector('.shareReview p')?.textContent") == "Use short labels."))
        self.assertEqual(words("global"), [])
        click("#saveMemory")
        self.assertTrue(until(lambda: words("global") == ["Use short labels."]))
        self.assertTrue(until(lambda: self.js("!document.querySelector('#memoryEditor').open") is True))
        click("#sheet [data-memory=forget]")
        self.assertTrue(until(lambda: self.js("document.querySelector('#memoryEditor').innerText.includes('Board history')") is True))
        click("#saveMemory")
        self.assertTrue(until(lambda: words("project") == []))
        self.assertEqual(words("global"), ["Use short labels."])
        self.assertTrue(until(lambda: self.js("!document.querySelector('#memoryEditor').open") is True))
        click("#sheet header [data-close]")
        self.assertTrue(until(lambda: self.js("!document.querySelector('#sheet').open") is True))
        click("#settings")
        click("#prefSteps [data-step='8']")
        self.assertTrue(until(lambda: self.js("document.querySelector('#prefs .memoryRows article p')?.textContent") == "Use short labels."))
        self.assertIs(self.js("!!document.querySelector('#prefs [data-memory=share]')"), False)
        click("#prefSteps [data-step='4']")
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#ownerRules')") is True))
        self.assertEqual(self.js("window.memoryHTTP"), [])

    def test_working_folder_requests_use_the_mac_bridge(self):
        pid = self.new("claude")
        post("/api/setup/done")
        self.window()
        path = "/Example/<test> & notes"
        self.js("document.querySelector('#more').click();document.querySelector('#workingFolders').click()")
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#addFolder')") is True))
        def request(button, expected):
            self.js("window.folderRequest=null")
            self.assertEqual(self.tell("click " + json.dumps(button)), "clicked")
            self.assertTrue(until(lambda: self.js("window.folderRequest") == expected))
            self.assertIs(self.js("document.querySelector('#addFolder').disabled"), True)
        def answer(**fields):
            self.js("window.workspaceAnswered(%s)" % json.dumps(dict(project=pid, **fields)))
            self.assertIs(self.js("document.querySelector('#addFolder').disabled"), False)
        add = {"project": pid, "workspace": "add"}
        request("#addFolder", add)
        answer(cancelled=True, ok=False)
        self.assertIs(self.js("document.querySelector('#workspaceStatus').hidden"), True)
        request("#addFolder", add)
        answer(ok=False, error="Couldn’t open <folder>.")
        self.assertEqual(self.js("document.querySelector('#workspaceStatus').textContent"), "Couldn’t open <folder>.")
        request("#addFolder", add)
        answer(ok=True)
        self.assertIs(self.js("!!document.querySelector('[data-remove-folder]')"), False)
        # The grant arrives in a project snapshot. No file chooser or real grant is involved.
        self.js("state.projects[0].gemini_folders=[%s];selectProject(%d)" % (json.dumps(path), pid))
        self.assertEqual(self.js("document.querySelector('#workingList bdi')?.textContent"), path)
        request("[data-remove-folder]", {"project": pid, "workspace": "remove", "path": path})
        self.js("state.projects[0].gemini_folders=[];selectProject(%d)" % pid)
        answer(ok=True)
        self.assertIs(self.js("!!document.querySelector('#workingList bdi')"), False)

    def test_solo_page_setup_and_vault(self):
        self.new("claude")
        post("/api/setup/done")
        self.window()
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#clock .solo')") is True))
        def press(selector):
            self.assertTrue(until(lambda: self.js("!!document.querySelector(%s)?.getClientRects().length" % json.dumps(selector)) is True), selector)
            self.assertEqual(self.tell("click " + json.dumps(selector)), "clicked")
        press("#more")
        press("#addVault")
        self.assertTrue(until(lambda: self.js("document.querySelector('#vaultPlan')?.innerText.includes('The agent will record')") is True))
        self.js("document.querySelector('#sheet').close()")
        self.js("document.querySelector('#new').click()")
        self.assertIs(self.js("!!document.querySelector('#createVault')"), False)
        self.js("window.folderChosen(" + json.dumps(str(self.tmp)) + ")")
        for size in (1, 2, 3):
            press("#startCatalog [data-kind=claude]")
            press("#enroll")
            self.assertTrue(until(lambda: self.js("document.querySelectorAll('#chosen .member').length") == size))
            self.assertIs(self.js("document.querySelector('#start').disabled"), size == 3)
            self.assertIs(self.js("!!document.querySelector('#lead')"), size == 3)

    def test_solo_page_keeps_a_departed_agents_draft_private(self):
        pid = self.new("claude", "codex")
        post("/api/setup/done")
        self.window()
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#to option[value=codex]')")))
        self.js("document.querySelector('#to').value='codex'; document.querySelector('#to').onchange(); document.querySelector('#notetext').value='Private draft'; document.querySelector('#notetext').oninput()")
        self.assertFalse(self.js("document.querySelector('#sendNote').disabled"))
        self.assertEqual(post("/api/act/remove-agent", project=pid, agent="codex"), {"ok": True})
        self.assertTrue(until(lambda: self.js("!!document.querySelector('#clock .solo')")))
        self.assertEqual(self.js("[document.querySelector('#to').value,document.querySelector('#notetext').value,document.querySelector('#sendNote').disabled]"), ["", "Private draft", True])
        self.assertFalse(self.js("!!document.querySelector('#to option[value=all]')"))
        self.js("document.querySelector('#to').value='claude'; document.querySelector('#to').onchange()")
        self.assertFalse(self.js("document.querySelector('#sendNote').disabled"))
        self.tell('click "#addAgent"')
        self.assertTrue(until(lambda: self.js("document.querySelector('#directorChoice')?.hidden === true")))

    def test_planted_scripts_do_not_run(self):
        bad = "<img src=x onerror=\"window.ran='%s'\"><script>window.ran='%s'</script>"; pid = self.new("claude", "codex"); post("/api/setup/done"); self.window(); self.js("$('#inboxScope').value='all'")
        # text from agents, everywhere it can come from
        post("/api/act/rename-agent", project=pid, agent="codex", label="<img src=x onerror=ran=1>"); post("/api/act/note", project=pid, to="codex", body=bad % ("note", "note")); post("/api/agent/ask_owner", project=pid, agent=every()[pid]["turn"], args={"question": bad % ("q", "q"), "context": bad % ("c", "c")})
        self.ask("claude", 1, "echo 1; " + bad % ("command", "command"), description=bad % ("said", "said")); self.one(pid, num=1); self.assertTrue(until(lambda: self.js("document.querySelectorAll('.request').length") == 1)); self.assertIn("<img src=x", self.js("document.querySelector('.request pre').textContent")); self.assertIn("&lt;img", self.js("document.querySelector('.request pre').innerHTML")); self.assertIn("<img", self.js("document.body.textContent"))
        self.assertIsNone(self.js("window.ran ?? null")); self.assertEqual(self.js("document.querySelectorAll('img[onerror], img[src=x]').length"), 0)
        # and if one ever got past that, the browser itself still refuses to run it
        self.js("(() => { const d = document.createElement('div'); d.innerHTML = %s; document.body.append(d); const s = document.createElement('script'); s.textContent = 'window.ran=2'; document.body.append(s); const a = document.createElement('a'); a.href = 'javascript:window.ran=3'; document.body.append(a); a.click() })()" % json.dumps(bad % ("raw", "raw"))); time.sleep(0.5); self.assertIsNone(self.js("window.ran ?? null"))
        self.assertEqual(self.js("(() => { document.querySelector('[data-permit=allow]').click(); return document.querySelectorAll('.request').length })()"), 1); time.sleep(0.5); self.assertEqual(len(self.waits(pid)), 1)      # a script's click is not the owner's
        self.click(1, "allow"); self.assertEqual(self.said("claude", 1), {"behavior": "allow"}); self.assertEqual(self.settled(pid), [(1, "allowed")])

    def test_a_trackpad_keeps_the_project_menu_open(self):
        """Two fingers seldom press without rolling a little, and a list that was scrolled runs on for a moment."""
        pids = [self.new("claude", "codex", wait=False) for _ in range(3)]; post("/api/setup/done"); self.window(); self.js("(window.list = document.querySelector('#projects'), list.style.maxHeight = '145px', list.style.flex = 'none', 1)")
        self.assertTrue(until(lambda: self.js("list.scrollHeight - list.clientHeight") > 40)); self.js("(window.log = [], list.addEventListener('scroll', () => log.push(list.scrollTop)), 1)")
        row = lambda n: "'#projects button[data-p=\"%d\"]'" % n; top = lambda: self.js("list.scrollTop"); menu = lambda: self.js("document.querySelector('#projectMenu').hidden ? null : +(document.querySelector('#projects [data-menu]')?.dataset.p ?? 0)"); order = self.js("[...document.querySelectorAll('#projects button')].map(b => +b.dataset.p)")
        def wheel(*steps):
            for pixels, phase, momentum in steps: self.tell("wheel '#projects'|%d|%d|%d" % (pixels, phase, momentum)); time.sleep(.016)
        def reset(): self.js("(document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true})), list.scrollTop = 0, 1)"); wheel((0, 4, 0)); time.sleep(.3); self.js("(log.length = 0, 1)"); self.assertIsNone(menu())
        def rolls(): wheel((-20, 1, 0), (-20, 2, 0), (0, 4, 0)); time.sleep(.2); return top() > 10
        self.assertTrue(until(rolls), "these events do not scroll, so they prove nothing")
        first, second = order[:2]; roll = ((-2, 1, 0), (-3, 2, 0), (0, 4, 0)); glide = [(-12, 0, 1)] + [(-d, 0, 2) for d in (10, 8, 6, 4, 2, 1)] + [(0, 0, 3)]
        for name, before, after in (("before", roll, ()), ("with", roll[:1], roll[1:]), ("after", (), roll), ("a long one after", (), [(-30, 1, 0)] + [(-30, 2, 0)] * 5 + [(0, 4, 0)] + glide), ("momentum", [(-6, 1, 0), (-6, 2, 0), (0, 4, 0)] + glide[:2], glide[2:])):
            with self.subTest(name):
                reset(); wheel(*before); self.tell("context " + row(second)); self.assertTrue(until(lambda: menu() == second, 5)); at = top(); wheel(*after); time.sleep(.4); self.assertEqual((menu(), self.js("document.activeElement.id")), (second, "removeProject"), self.js("log")); self.assertLessEqual(abs(top() - at), 1)
        # and afterwards the list scrolls again, also after a choice
        reset(); self.assertTrue(until(rolls)); self.assertEqual(self.js("[list.style.overflow, list.style.paddingRight]"), ["", ""])
        # a list that has really moved takes the menu away: nobody can put this one back
        self.tell("context " + row(second)); self.assertTrue(until(lambda: menu() == second, 5)); self.js("(list.style.maxHeight = 'none', 1)"); self.assertTrue(until(lambda: menu() is None, 5))

    def test_release_notes_only_format_bold_and_code(self):
        self.new("claude", "codex")
        post("/api/setup/done")
        self.window()
        literal = '<b>plain</b> <img src=x onerror="window.ran=1"> [link](https://example.org) * `'
        note = {"version": "1.2.3", "text": "- **Read this** and `<tag> & **stars**` " + literal}
        update = {"on": True, "state": "available", "text": "Update available", "notes": [note], "can": {"install": True}}
        self.js("(updateChanged(%s), 1)" % json.dumps(update))
        self.assertEqual(self.tell('click "#updateInfo"'), "clicked")
        self.assertTrue(until(lambda: self.js("document.querySelector('#updateBox').open")))
        result = self.js("(() => { const p = document.querySelector('#updateBody p.bullet'); "
                         "return [p.textContent, ...Array.from(p.querySelectorAll('*'), el => el.tagName)] })()")
        self.assertEqual(result, ["Read this and <tag> & **stars** " + literal, "STRONG", "CODE"])

    def test_closing_the_update_dialog_calls_nothing_off(self):
        """It promises that the update goes on by itself. Only Not now may tell the app to stop it."""
        self.new("claude", "codex"); post("/api/setup/done"); self.window(); self.js("(window.sent = [], webkit.messageHandlers.update.postMessage = m => { sent.push(m.do) }, 1)")
        shown = lambda: self.js("document.querySelector('#updateBox').open"); text = lambda part: self.js("document.querySelector('%s').innerText" % part) or ""; press = lambda at: self.assertEqual(self.tell("click " + json.dumps(at)), "clicked")
        for state, why, words in (("stopping", "", "The update will continue automatically when the agents finish."), ("stuck", "Codex in Test: could not be closed", "The update will continue automatically once all agents close.")):
            self.js("(updateChanged(%s), 1)" % json.dumps({"on": True, "state": state, "text": "An update", "why": why, "version": "1.0.0", "new": "1.0.1", "notes": [], "auto": False, "restart": "pick_up", "looked": 0, "problem": "", "can": {"cancel": True, "close_now": state == "stopping", "install": state == "stuck"}}))
            press("#updateStatus"); self.assertTrue(until(shown), state); self.assertIn(words, text("#updateProgress")); self.assertIn(why, text("#updateBody"))
            press("#updateBox [data-close]"); self.assertTrue(until(lambda: shown() is False), state); self.assertEqual(self.js("sent"), [])
        press("#updateStatus"); self.assertTrue(until(shown)); press("#updateActions [data-update=cancel]"); self.assertTrue(until(lambda: self.js("sent") == ["cancel"]), self.js("sent"))

    def test_removing_from_the_project_menu(self):
        """A right-click on a project that is not the open one: everything that follows is about that one."""
        here, other = (self.new("claude", "codex") for _ in range(2)); post("/api/setup/done"); self.window(); row = lambda n: "#projects [data-p=\"%d\"]" % n; there = lambda s: self.js("!!document.querySelector(%s)" % json.dumps(s)); click = lambda s, how="click": self.tell("%s %s" % (how, json.dumps(s)))
        self.js("(window.asked = [], window.ask0 = fetch, window.fetch = (url, o) => { if (o?.body) asked.push([String(url), JSON.parse(o.body)]); return ask0(url, o) }, 1)")
        click(row(here)); self.assertTrue(until(lambda: there(row(here) + "[aria-current=true]"))); click("#more"); self.assertTrue(until(lambda: there("#sheet[open]"))); self.assertFalse(there("#remove")); self.assertEqual(self.js("[...document.querySelectorAll('#sheet button')].filter(b => /remove/i.test(b.textContent)).length"), 0); self.js("(document.querySelector('#sheet').close(), 1)")
        click(row(other), "context"); self.assertTrue(until(lambda: self.js("!document.querySelector('#projectMenu').hidden"))); self.assertEqual(self.js("document.querySelector('#removeProject').textContent"), "Remove project from board"); self.assertTrue(there(row(here) + "[aria-current=true]")); self.assertEqual(self.js("asked.length"), 0)
        click("#removeProject"); self.assertTrue(until(lambda: there("#confirmRemove"))); self.assertEqual(self.js("document.querySelector('#removal h2').textContent"), every()[other]["name"]); self.assertEqual(len(every()), 2)      # so far it only asked
        click("#confirmRemove"); self.assertTrue(until(lambda: other not in every(), 40)); self.assertIn(here, every()); self.assertEqual([(u.rsplit("/", 1)[-1], b["project"]) for u, b in self.js("asked")], [("removal-plan", other), ("remove", other)]); self.assertTrue(until(lambda: not there(row(other)) and there(row(here) + "[aria-current=true]"))); self.assertEqual(len(self.open(here)), 2)

    def test_clicks_in_the_window(self):
        pid = self.new("claude", "codex"); post("/api/setup/done"); self.window(); self.js("$('#inboxScope').value='all'")
        self.ask("claude", 1, "make two"); self.one(pid, num=1); self.click(1, "deny"); self.assertEqual(self.said("claude", 1)["behavior"], "deny")
        # what is new since the owner looked is never allowed by an old click
        self.ask("claude", 2, "make three"); self.one(pid, num=2); self.assertTrue(until(lambda: self.ready(2, "allow"))); self.js("(document.querySelector('.request').dataset.mark = 'old', 1)"); self.click(2, "allow"); self.assertTrue(until(lambda: "just changed" in self.js("document.body.innerText"))); self.assertEqual(len(self.waits(pid)), 1)
        # the title bar follows the page, dark until someone chooses otherwise
        self.assertTrue(until(lambda: self.tell("look") == "NSAppearanceNameDarkAqua", 5)); look = lambda theme: (self.js("(window.webkit.messageHandlers.dashboard.postMessage({theme: '%s'}), 1)" % theme), time.sleep(0.2), self.tell("look"))[2]
        self.assertEqual([look(x) for x in ("light", "dark", "auto", "odd", "dark")], ["NSAppearanceNameAqua", "NSAppearanceNameDarkAqua", None, None, "NSAppearanceNameDarkAqua"])

    def test_a_page_from_elsewhere(self):
        pid = self.new("claude", "codex"); self.ask("claude", 1, "make one"); self.one(pid, num=1)
        # a page that did not come from the board gets nothing sent, even by the right program
        port = int(os.environ.get("BOARD_TEST_PAGE_PORT", B.PORT + 5000))
        fake = "import http.server, socketserver\nhttp.server.HTTPServer.server_bind = socketserver.TCPServer.server_bind      # as in local_server.py\nclass H(http.server.BaseHTTPRequestHandler):\n    def do_GET(self): open('%s', 'a').write(self.command + self.path + ' '); self.send_response(200); self.send_header('Content-Type', 'text/html'); self.end_headers(); self.wfile.write(b'<script>var state={projects:[1]};var told=null;function approvalAnswered(x){told=x}</script>')\n    do_POST = do_GET\n    def log_message(self, *a): pass\nhttp.server.HTTPServer(('127.0.0.1', %d), H).serve_forever()" % (self.tmp + '/heard', port)
        f = subprocess.Popen([sys.executable, "-c", fake]); self.addCleanup(lambda: (f.kill(), f.wait()))
        def there():
            try: return b"told=null" in B.urllib.request.build_opener(B.urllib.request.ProxyHandler({})).open("http://127.0.0.1:%d/" % port).read()
            except OSError: return False
        self.assertTrue(until(there)); self.assertIsNone(f.poll()); mark = self.waits(pid)[0]["mark"]; self.env["BOARD_PORT"] = str(port); self.window(); self.js("(window.webkit.messageHandlers.approval.postMessage({project: %d, num: 1, answer: 'allow', mark: '%s'}), 1)" % (pid, mark)); self.assertTrue(until(lambda: self.js("told"))); self.assertEqual(self.js("told.ok"), False); self.assertEqual(len(self.waits(pid)), 1)
        # The private connection checks the port even for a valid Memory request.
        self.assertIs(self.memory_request("list", {"scope": "global"})["ok"], False)
        # This fixture can embed frames. A child of the same origin is refused by
        # WebKit's handler before it can attempt the private connection.
        self.assertIs(self.js("""(() => {
            const frame=document.createElement("iframe");
            frame.onload=()=>{
                const script=frame.contentDocument.createElement("script");
                script.textContent="webkit.messageHandlers.memory.postMessage({action:'list',data:{scope:'global'}}).then(r=>parent.childReply=r)";
                frame.contentDocument.body.appendChild(script);
            };
            frame.src="/child";document.body.appendChild(frame);return true;
        })()""".replace("\n", " ")), True)
        self.assertTrue(until(lambda: self.js("!!window.childReply") is True, 6))
        self.assertIs(self.js("childReply.ok"), False)
        self.assertIn("refused", self.js("childReply.error"))
        # nor is it loaded, asked to quit, or believed
        heard = Path(self.tmp) / "heard"; heard.write_text(""); [self.tell(x) for x in ("load", "poll")]; time.sleep(1.5); self.assertEqual(self.tell("quit YES"), [True, []]); self.tell("goodbye"); said = heard.read_text().split(); self.assertGreater(len(said), 3); self.assertEqual(set(said), {"GET/api/health", "GET/api/badge"})

    def test_quitting_from_the_window(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); self.window(); go, said = self.tell("quit NO"); self.assertFalse(go); self.assertEqual(len(said), 1); self.assertIn("Quit RookTurn TEST and end 2 agents?|These end: Claude and Codex in P ", said[0]); self.assertIn("|Quit and end agents", said[0]); self.assertTrue(self.up(pid))
        go, said = self.tell("quit YES"); self.assertTrue(go); self.assertEqual(said[1:3], ["Ending 2 agents\u2026", "done"]); self.assertIn("Not every agent ended|Codex in P ", said[3]); self.assertIn("|Quit anyway", said[3]); self.assertEqual(len(said), 4); self.assertEqual(every()[pid]["agents"]["claude"]["state"], "offline")
        self.tell("goodbye"); self.assertEqual(self.srv.wait(5), 0)

    def test_quitting_when_the_board_cannot_say(self):
        """No answer is not the same as nothing running. And with nothing running, what is just opening still ends."""
        port, plan, about = B.PORT + 5000, Path(self.tmp) / "plan", json.loads((B.APP / "app.json").read_text()); us = {"app": about["id"], "build": about["build"]}
        fake = "import http.server, socketserver\nhttp.server.HTTPServer.server_bind = socketserver.TCPServer.server_bind      # as in local_server.py\nimport json, time\nclass H(http.server.BaseHTTPRequestHandler):\n    def do_GET(self):\n        open(%r, 'a').write(self.path + ' '); text, wait = json.load(open(%r)).get(self.path, ['', 0]); time.sleep(wait); self.send_response(200); self.end_headers(); self.wfile.write(text.encode())\n    do_POST = do_GET\n    def log_message(self, *a): pass\nhttp.server.ThreadingHTTPServer(('127.0.0.1', %d), H).serve_forever()" % (self.tmp + "/heard", str(plan), port)
        def says(health=json.dumps(us), wait=0, **more): plan.write_text(json.dumps(dict({"/api/health": [health, wait]}, **{"/api/" + k.replace("_", "-"): [v if isinstance(v, str) else json.dumps(v), 0] for k, v in more.items()}))); (Path(self.tmp) / "heard").write_text("")
        def quit(answer): go, said = self.tell("quit " + answer); return go, said, set((Path(self.tmp) / "heard").read_text().split()) - {"/api/health", "/", "/favicon.ico"}      # the last two are the page itself
        says(); f = subprocess.Popen([sys.executable, "-c", fake]); self.addCleanup(lambda: (f.kill(), f.wait())); self.assertTrue(until(lambda: not subprocess.run(["/usr/bin/curl", "-q", "--noproxy", "*", "-s", "http://127.0.0.1:%d/" % port]).returncode)); self.assertIsNone(f.poll())
        self.w = subprocess.Popen([str(self.program)], env=dict(self.env, BOARD_PORT=str(port)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        says(quit_plan={"count": 0}, end_all={"stuck": []}); self.assertEqual(quit("NO"), (True, ["Quitting\u2026", "done"], {"/api/quit-plan", "/api/end-all"}))
        says(quit_plan={"count": 0}, end_all={"stuck": ["Codex in P: still running."]}); go, said, _ = quit("NO"); self.assertFalse(go); self.assertIn("Not every agent ended|Codex in P: still running.", said[2])
        for bad in ({"error": "No list."}, "", {}, {"count": "2"}):
            for answer in ("NO", "YES"): says(quit_plan=bad, end_all={"stuck": []}); go, said, heard = quit(answer); self.assertEqual((go, len(said), heard), (answer == "YES", 1, {"/api/quit-plan"}), bad); self.assertIn("could not be checked|" + ("No list." if "error" in bad else "The board did not answer."), said[0])
        says(wait=7); go, said, heard = quit("NO"); self.assertEqual((go, len(said), heard), (False, 1, set()))      # ours or not, it hangs
        for other in ("<html>", json.dumps(dict(us, build=us['build'] + 1))): says(other); self.assertEqual(quit("NO"), (True, [], set()))
        f.kill(); f.wait(); self.assertEqual(quit("NO")[:2], (True, []))

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Window.__dict__: setattr(Window, n, None)
if __name__ == "__main__": unittest.main()
