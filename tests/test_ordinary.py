"""Everything a board without a running phase says, whom it wakes and how its clocks run, in one long walk: one agent, a pair and a team.

tests/ordinary.json starts with version 0.11.0 (dd07234) and includes the expected memory
counts, withdrawal flag and labelled task context from 0.15.0. Regenerate it with
python3 tests/test_ordinary.py SOURCE_FOLDER > tests/ordinary.json
Change that file only when one of these words, wakings or clocks is meant to change.
"""
import atexit, json, os, re, shutil, sys, tempfile, time, unittest, unittest.mock as mock
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else os.environ.get("BOARD_APP") or str(HERE.parent / "src")]
OWN = tempfile.mkdtemp(); atexit.register(shutil.rmtree, OWN, True); os.makedirs(OWN + "/home"); os.environ.update(BOARD_DATA=OWN + "/data", BOARD_HOME=OWN + "/home", HOME=OWN + "/home")
import server

def walk(S):
    out, clock = [], [1000.0]
    def tick(): return clock[0]
    class Now:      # time passes only from one step to the next, so it is the same in each run
        strftime, localtime = staticmethod(time.strftime), staticmethod(time.localtime); sleep = staticmethod(lambda s: None); time = monotonic = staticmethod(tick)
    def board(*kinds, planning=False):
        b = S.Board(":memory:"); b.cond.acquire(); b.opened = -1000
        pid = S.add_project(b, "/tmp/Harbor", "Map the harbor", [{"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None} for k in kinds], 0)
        if not planning: b.run("UPDATE projects SET phase='working', planners='[]', turn='claude' WHERE id=?", pid)
        for a in b.ids(pid): b.beat(pid, a)
        return b, pid
    def note(what, b, pid):
        s = b.snapshot()["projects"][0]; out.append([what, json.loads(re.sub(r"\d{3,}\.\d+", "0", json.dumps({k: v for k, v in s.items() if k != "messages"}))), [[m["sender"], m["recipient"], m["kind"], m["body"]] for m in s["messages"]]])
    def go(b, pid, who, tool, **a):
        clock[0] += 1
        try: out.append([who, tool, b.use(tool, pid, who, a)])
        except S.BoardError as e: out.append([who, tool, "REFUSED: " + str(e)])
    def hear(b, pid, *who):
        for w in who: clock[0] += 1; b.beat(pid, w); out.append([w, "wait", b.wait(pid, w, 0)])
    def early(b, pid, *who):
        for w in who: b.facts(pid, w)["last_call"] = 1; out.append([w, "ended its turn", b.left_early(pid, w)])
    with mock.patch.object(S, "time", Now), mock.patch.object(S, "notify", lambda *a: None), mock.patch.object(S, "TOO_SOON", 0), mock.patch.object(S, "PAUSE_AFTER", 0):
        for kinds in (("claude",), ("claude", "codex"), ("claude", "codex", "gemini")):
            pair, team = len(kinds) == 2, len(kinds) > 2; last = kinds[-1]; b, pid = board(*kinds, planning=True)
            hear(b, pid, *kinds); note("the start", b, pid)
            if len(kinds) > 1:
                for n in range(3):
                    if n == 0: go(b, pid, "claude", "add_todos", items=[{"title": "Read the tide tables", "owner": "codex"}])
                    go(b, pid, "claude", "done", message="plan %d" % n, first_control="claude"); hear(b, pid, "codex"); go(b, pid, "codex", "done", message="fine %d" % n, first_control="claude"); hear(b, pid, "claude")
            b, pid = board(*kinds); hear(b, pid, *kinds); early(b, pid, *kinds)
            go(b, pid, "claude", "add_todos", items=[{"title": "Draw the pier"}, {"title": "Name the buoys", "owner": last}]); go(b, pid, "claude", "start_todo", number=1); go(b, pid, last, "start_todo", number=2)
            go(b, pid, "claude", "finish_todo", number=2); go(b, pid, "claude", "open_board"); go(b, pid, "claude", "done", message="Over", to=last)
            b.note(pid, "all", "How far are you?"); early(b, pid, "claude"); hear(b, pid, *kinds); go(b, pid, "claude", "open_board"); go(b, pid, "claude", "tell_owner", message="Half way.")
            go(b, pid, "claude", "ask_owner", question="Blue or red?", options=["Blue", "Red"], todo_number=1); go(b, pid, "claude", "give_owner_todo", title="Look at the pier", details="Go there"); note("a question is out", b, pid)
            if len(kinds) > 1:
                go(b, pid, "claude", "ask_members", tasks=[{"member": "codex", "task": "Count the buoys"}]); hear(b, pid, *kinds); early(b, pid, "codex"); go(b, pid, "codex", "report", report="Nine."); go(b, pid, "claude", "status")
                go(b, pid, "claude", "done", message="Your turn", to=last); hear(b, pid, *kinds); early(b, pid, *kinds); note("handed over", b, pid)
            else: go(b, pid, "claude", "done", message="Your turn")
            go(b, pid, last, "start_todo", number=2); b.decide(pid, 1, "Blue"); b.complete(pid, 1, True, "It stands"); go(b, pid, last, "finish_todo", number=2, result="Nine names, read twice"); hear(b, pid, *kinds)
            go(b, pid, "claude", "acknowledge", items=["D1", "Y1"]); go(b, pid, last, "done", message="Named", first_control="claude"); go(b, pid, last, "open_board"); hear(b, pid, *kinds); go(b, pid, "claude", "take_control"); note("back", b, pid)
            go(b, pid, "claude", "edit_todo", number=1, title="Draw the long pier"); go(b, pid, "claude", "start_todo", number=1); b.stop_work(pid, True); early(b, pid, *kinds); hear(b, pid, *kinds); go(b, pid, "claude", "finish_todo", number=1, result="Drawn"); note("paused", b, pid)
            b.stop_work(pid, False); hear(b, pid, *kinds); go(b, pid, "claude", "open_board"); hear(b, pid, *kinds); b.add_todos(pid, "owner", [{"title": "Paint it", "owner": last}]); hear(b, pid, *kinds); note("the board is open", b, pid)
            go(b, pid, "claude", "take_control"); go(b, pid, "claude", "status", full=True); go(b, pid, "claude", "status", show=["#1", "D1", "todos", "messages"]); go(b, pid, last, "status")
            if len(kinds) > 1:
                go(b, pid, "claude", "done", message="Paint, please", to=last); go(b, pid, last, "start_todo", number=3); b.facts(pid, last).update(seen=0, down="Its Terminal closed"); b.rescue(); clock[0] += 100; b.beat(pid, "claude"); b.rescue(); hear(b, pid, "claude"); note("one was gone", b, pid)
                try: b.give_control(pid, last)
                except S.BoardError as e: out.append(str(e))
                b.remove_agent(pid, last); hear(b, pid, "claude"); note("one was removed", b, pid)
    return out

class Ordinary(unittest.TestCase):
    def test_without_a_phase_nothing_has_changed(self):
        now, then = json.loads(json.dumps(walk(server))), json.loads((HERE / "ordinary.json").read_text(encoding="utf-8")); self.assertEqual(len(now), len(then)); self.assertGreater(len(now), 200)
        for a, b in zip(now, then): self.assertEqual(a, b)

if __name__ == "__main__":
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]): print("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in walk(server)) + "\n]")
    else: unittest.main()
