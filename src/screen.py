"""What a terminal would show: enough of one to read an agent's screen without a window. Colours are ignored."""
import codecs
import re
import unicodedata

# Text, one control character, or one whole escape sequence. What is left over at the end is an unfinished one.
TOKEN = re.compile(r"[^\x00-\x1f\x7f\x9b]+|\x1b\[([<-?]*)([\d;:]*)([ -/]*)([@-~])|\x1b[\]PX^_](?:[^\x07\x1b]|\x1b(?!\\))*(?:\x07|\x1b\\)|\x1b[ -/]+[0-~]|\x1b[0-Z\\`-~]|[\x00-\x1a\x1c-\x1f\x7f\x9b]")
LONGEST = 65536          # characters an unfinished sequence may grow to before it is dropped


def width(ch):
    if ch < "\u0300":
        return 1
    if unicodedata.combining(ch) or ch in "\u200b\u200c\u200d\u2060\ufeff" or "\ufe00" <= ch <= "\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


class Screen:
    def __init__(self, rows, cols):
        self.rows, self.cols, self.modes = rows, cols, {}
        self.decode, self.rest = codecs.getincrementaldecoder("utf-8")("replace"), ""
        self.other = None      # the main screen, while a program uses the second one
        self.reset()

    def reset(self):
        self.lines = [self.blank() for _ in range(self.rows)]
        self.y = self.x = 0
        self.wrap = False      # the last column was written, so the next character starts a new line
        self.top, self.bottom, self.saved = 0, self.rows - 1, (0, 0)

    def blank(self):
        return [" "] * self.cols

    def resize(self, rows, cols):
        def fit(lines):
            lines = [(line + [" "] * cols)[:cols] for line in lines]
            return lines[-rows:] if len(lines) > rows else lines + [[" "] * cols for _ in range(rows - len(lines))]
        lost = max(0, self.rows - rows)
        self.lines, self.other = fit(self.lines), self.other and (fit(self.other[0]), self.other[1])
        self.rows, self.cols, self.top, self.bottom, self.wrap = rows, cols, 0, rows - 1, False
        self.y, self.x = min(max(self.y - lost, 0), rows - 1), min(self.x, cols - 1)

    def text(self):
        return ["".join(line).rstrip() for line in self.lines]

    def feed(self, data):
        """Take in what the program wrote. Returns the replies a terminal would send back."""
        text, replies, at = self.rest + self.decode.decode(data), [], 0
        for m in TOKEN.finditer(text):
            if m.start() != at:
                break
            at = m.end()
            t = m.group(0)
            if m.group(4):
                r = self.csi(m.group(1), m.group(2), m.group(3), m.group(4))
                if r:
                    replies.append(r)
            elif t[0] == "\x1b":
                self.escape(t)
            elif t < " " or t in "\x7f\x9b":
                self.control(t)
            else:
                self.write(t)
        self.rest = text[at:] if len(text) - at < LONGEST else ""
        return "".join(replies).encode()

    def write(self, text):
        for ch in text:
            w = width(ch)
            if not w:
                x = self.x if self.wrap else self.x - 1
                while x > 0 and not self.lines[self.y][x]:
                    x -= 1
                if x >= 0:
                    self.lines[self.y][x] += ch
                continue
            if self.wrap or self.x + w > self.cols:
                self.x, self.wrap = 0, False
                self.down()
            line = self.lines[self.y]
            line[self.x] = ch
            if w == 2 and self.x + 1 < self.cols:
                line[self.x + 1] = ""
            self.x += w
            if self.x >= self.cols:
                self.x, self.wrap = self.cols - 1, True

    def down(self):
        if self.y == self.bottom:
            self.scroll(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def scroll(self, n, top=None):
        """Move the lines of the scrolling part up by n, or down when n is negative."""
        top = self.top if top is None else top
        for _ in range(min(abs(n), self.rows)):
            self.lines.insert(self.bottom + (n > 0), self.blank()) if n > 0 else self.lines.insert(top, self.blank())
            del self.lines[top if n > 0 else self.bottom + 1]

    def control(self, c):
        if c == "\r":
            self.x, self.wrap = 0, False
        elif c in "\n\x0b\x0c":
            self.down()
            self.wrap = False
        elif c == "\b":
            self.x, self.wrap = max(0, self.x - 1), False
        elif c == "\t":
            self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)

    def escape(self, t):
        if t == "\x1b7":
            self.saved = self.y, self.x
        elif t == "\x1b8":
            (self.y, self.x), self.wrap = self.saved, False
        elif t == "\x1bM":
            self.scroll(-1) if self.y == self.top else self.move(self.y - 1, self.x)
        elif t in ("\x1bD", "\x1bE"):
            self.down()
            self.x = 0 if t == "\x1bE" else self.x
        elif t == "\x1bc":
            self.other, self.modes = None, {}
            self.reset()

    def move(self, y, x):
        self.y, self.x, self.wrap = min(max(y, 0), self.rows - 1), min(max(x, 0), self.cols - 1), False

    def csi(self, private, numbers, middle, what):
        if private == "?" and what in "hl":
            for n in numbers.split(";"):
                self.mode(n, what == "h")
            return ""
        if private or middle:
            return ""
        ns = [int(n) if n.isdigit() else 0 for n in numbers.split(";")]
        n = min(ns[0] or 1, 9999)
        line = self.lines[self.y]
        if what in "JKLMP@X":
            self.wrap = False
        if what in "ABCDEFGd`aeHf":
            y, x = {"A": (self.y - n, self.x), "B": (self.y + n, self.x), "e": (self.y + n, self.x), "C": (self.y, self.x + n), "a": (self.y, self.x + n), "D": (self.y, self.x - n), "E": (self.y + n, 0), "F": (self.y - n, 0),
                    "G": (self.y, n - 1), "`": (self.y, n - 1), "d": (n - 1, self.x)}.get(what, (n - 1, (ns[1] or 1) - 1 if len(ns) > 1 else 0))
            self.move(y, x)
        elif what == "J":
            if ns[0] == 0:
                line[self.x:] = [" "] * (self.cols - self.x)
                self.lines[self.y + 1:] = [self.blank() for _ in range(self.rows - self.y - 1)]
            elif ns[0] == 1:
                self.lines[:self.y] = [self.blank() for _ in range(self.y)]
                line[:self.x + 1] = [" "] * (self.x + 1)
            elif ns[0] == 2:
                self.lines = [self.blank() for _ in range(self.rows)]
        elif what == "K":
            a, b = {0: (self.x, self.cols), 1: (0, self.x + 1)}.get(ns[0], (0, self.cols))
            line[a:b] = [" "] * (b - a)
        elif what in "LM" and self.top <= self.y <= self.bottom:
            self.scroll(n if what == "M" else -n, self.y)
            self.x = 0
        elif what == "P":
            self.lines[self.y] = (line[:self.x] + line[self.x + n:] + self.blank())[:self.cols]
        elif what == "@":
            self.lines[self.y] = (line[:self.x] + [" "] * min(n, self.cols) + line[self.x:])[:self.cols]
        elif what == "X":
            end = min(self.x + n, self.cols)
            line[self.x:end] = [" "] * (end - self.x)
        elif what in "ST":
            self.scroll(n if what == "S" else -n)
        elif what == "r":
            top, bottom = (ns[0] or 1) - 1, (ns[1] if len(ns) > 1 and ns[1] else self.rows) - 1
            if 0 <= top < bottom < self.rows:
                self.top, self.bottom = top, bottom
                self.move(0, 0)
        elif what == "s":
            self.saved = self.y, self.x
        elif what == "u":
            self.move(*self.saved)
        elif what == "b" and self.x:
            self.write((line[self.x - 1] or " ") * min(n, self.cols))
        elif what == "n" and ns[0] in (5, 6):
            return "\x1b[0n" if ns[0] == 5 else "\x1b[%d;%dR" % (self.y + 1, self.x + 1)
        elif what == "c" and not ns[0]:
            return "\x1b[?62;22c"
        return ""

    def mode(self, n, on):
        self.modes[n] = on
        if n in ("47", "1047", "1049") and on != bool(self.other):
            if on:
                self.other = self.lines, (self.y, self.x)
                self.lines = [self.blank() for _ in range(self.rows)]
            else:
                self.lines, (self.y, self.x) = self.other
                self.other, self.wrap = None, False
            self.top, self.bottom = 0, self.rows - 1

    def paint(self):
        """What makes another terminal show the same: its modes, its text and the place of the cursor."""
        modes = "".join("\x1b[?%s%s" % (n, "h" if on else "l") for n, on in self.modes.items() if n.isdigit() and n != "2026")
        return ("\x1b[2J\x1b[H" + modes + "\x1b[H\x1b[2J" + "\r\n".join(self.text()) + "\x1b[%d;%dH" % (self.y + 1, self.x + 1)).encode("utf-8", "replace")
