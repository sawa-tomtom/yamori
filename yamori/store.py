"""データの保存と、アプリの「できること」。画面もLLM(予定)もここを呼ぶ。"""
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS shopping(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS chores(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  interval_days INTEGER NOT NULL, last_done TEXT);
CREATE TABLE IF NOT EXISTS garbage(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  weekdays TEXT NOT NULL, weeks TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS conversations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS mails(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, category TEXT NOT NULL, due TEXT,
  summary TEXT NOT NULL, path TEXT NOT NULL, created TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sent(day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, date TEXT, time TEXT,
  done INTEGER NOT NULL DEFAULT 0, reminded INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS purchases(name TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(name, day));
CREATE TABLE IF NOT EXISTS belongings(id INTEGER PRIMARY KEY, name TEXT NOT NULL, checked TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profile(
  id INTEGER PRIMARY KEY CHECK (id = 1), text TEXT NOT NULL, upto INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS greetings(
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, conversation_id INTEGER NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS subscriptions(
  endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL);
"""

TABLES = {"shopping", "chores", "garbage", "tasks", "belongings"}


def _ints(text):
    return [int(x) for x in text.split(",") if x]


def collects_on(weekdays, weeks, day):
    """weekdays: 0=月..6=日。weeks: 第何週か(空なら毎週)。"""
    if day.weekday() not in weekdays:
        return False
    return not weeks or (day.day - 1) // 7 + 1 in weeks


class Store:
    def __init__(self, path):
        self.path = path
        with self._db() as db:
            db.executescript(SCHEMA)
            db.execute("DROP TABLE IF EXISTS memory_originals")
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name='memories'").fetchone()[0]
            if "AUTOINCREMENT" not in sql:
                db.executescript("""
                    BEGIN;
                    ALTER TABLE memories RENAME TO memories_old;
                    CREATE TABLE memories(id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE);
                    INSERT INTO memories SELECT * FROM memories_old;
                    DROP TABLE memories_old;
                    COMMIT;""")
            if "category" not in [r["name"] for r in db.execute("PRAGMA table_info(memories)")]:
                db.execute("ALTER TABLE memories ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            if "tidy" not in [r["name"] for r in db.execute("PRAGMA table_info(memories)")]:
                db.execute("ALTER TABLE memories ADD COLUMN tidy INTEGER NOT NULL DEFAULT 0")
            if "body" not in [r["name"] for r in db.execute("PRAGMA table_info(mails)")]:
                db.execute("ALTER TABLE mails ADD COLUMN body TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _run(self, sql, *args):
        with self._db() as db:
            return db.execute(sql, args).rowcount

    def _all(self, sql, *args):
        with self._db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def delete(self, table, item_id):
        if table not in TABLES:
            raise ValueError(table)
        return self._run(f"DELETE FROM {table} WHERE id=?", item_id)

    # プッシュ通知の宛先
    def add_subscription(self, endpoint, p256dh, auth):
        self._run("INSERT OR REPLACE INTO subscriptions VALUES(?,?,?)", endpoint, p256dh, auth)

    def remove_subscription(self, endpoint):
        self._run("DELETE FROM subscriptions WHERE endpoint=?", endpoint)

    def subscriptions(self):
        return [{"endpoint": r["endpoint"], "keys": {"p256dh": r["p256dh"], "auth": r["auth"]}}
                for r in self._all("SELECT * FROM subscriptions")]

    def put(self, table, item_id, values):
        """IDを指定して保存する(なければ追加)。画面での変更や「元に戻す」に使う。"""
        if table not in TABLES:
            raise ValueError(table)
        row = {"id": item_id, **values}
        self._run(f"INSERT OR REPLACE INTO {table}({', '.join(row)}) "
                  f"VALUES({', '.join('?' * len(row))})", *row.values())

    # 書類
    MAIL = "id, title, category, due, summary, path, created, done"

    def mails(self, query=""):
        words = query.split()[:5]
        where = " AND ".join(["instr(lower(title||' '||category||' '||summary||' '||body), lower(?)) > 0"] * len(words))
        return self._all(f"SELECT {self.MAIL} FROM mails {'WHERE ' + where if where else ''} ORDER BY id DESC", *words)

    def mail(self, mail_id):
        rows = self._all(f"SELECT {self.MAIL} FROM mails WHERE id=?", mail_id)
        return rows[0] if rows else None

    def mail_body(self, mail_id):
        rows = self._all("SELECT body FROM mails WHERE id=?", mail_id)
        return rows[0]["body"] if rows else ""

    def add_mail(self, title, category, due, summary, path, created, body=""):
        with self._db() as db:
            return db.execute("INSERT INTO mails(title, category, due, summary, path, created, body) "
                              "VALUES(?,?,?,?,?,?,?)",
                              (title, category, due, summary, path, created, body)).lastrowid

    def update_mail(self, mail_id, title, category, due, done, path):
        self._run("UPDATE mails SET title=?, category=?, due=?, done=?, path=? WHERE id=?",
                  title, category, due, int(done), path, mail_id)

    def delete_mail(self, mail_id):
        self._run("DELETE FROM mails WHERE id=?", mail_id)

    # 会話
    def conversations(self):
        return self._all("SELECT c.id, c.title FROM conversations c JOIN messages m "
                         "ON m.conversation_id=c.id GROUP BY c.id ORDER BY MAX(m.id) DESC")

    def messages(self, conversation_id):
        return self._all("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id",
                         conversation_id)

    def add_exchange(self, conversation_id, question, answer):
        """質問と返事をまとめて保存して、会話のIDを返す。"""
        with self._db() as db:
            if not db.execute("SELECT 1 FROM conversations WHERE id=?", (conversation_id,)).fetchone():
                conversation_id = db.execute("INSERT INTO conversations(title) VALUES(?)",
                                             (question[:30],)).lastrowid
            db.executemany("INSERT INTO messages(conversation_id, role, content) VALUES(?,?,?)",
                           [(conversation_id, "user", question), (conversation_id, "assistant", answer)])
        return conversation_id

    def rename_conversation(self, conversation_id, title):
        self._run("UPDATE conversations SET title=? WHERE id=?", title, conversation_id)

    def start_conversation(self, title, text):
        """yamori の方から始める会話。"""
        with self._db() as db:
            conversation_id = db.execute("INSERT INTO conversations(title) VALUES(?)", (title,)).lastrowid
            db.execute("INSERT INTO messages(conversation_id, role, content) VALUES(?,?,?)",
                       (conversation_id, "assistant", text))
        return conversation_id

    def add_greeting(self, day, conversation_id, text):
        self._run("INSERT INTO greetings(day, conversation_id, text) VALUES(?,?,?)", day, conversation_id, text)

    def greeting(self, day):
        rows = self._all("SELECT g.conversation_id, g.text FROM greetings g JOIN conversations c "
                         "ON c.id=g.conversation_id WHERE g.day=? ORDER BY g.id DESC LIMIT 1", day)
        return rows[0] if rows else None

    def delete_conversation(self, conversation_id):
        self._run("DELETE FROM messages WHERE conversation_id=?", conversation_id)
        return self._run("DELETE FROM conversations WHERE id=?", conversation_id)

    # 買った記録と「そろそろ切れそう」
    def record_purchase(self, name, day, done=True):
        if done:
            self._run("INSERT OR IGNORE INTO purchases VALUES(?,?)", name, day.isoformat())
        else:  # 同じ日の押し間違いは取り消す
            self._run("DELETE FROM purchases WHERE name=? AND day=?", name, day.isoformat())

    def running_out(self, today):
        """3回以上買った物のうち、いつもの間隔に近づいた(過ぎた)ものを返す。"""
        history = {}
        for row in self._all("SELECT name, day FROM purchases ORDER BY day"):
            history.setdefault(row["name"], []).append(date.fromisoformat(row["day"]))
        pending = {i["name"] for i in self.shopping() if not i["done"]}
        result = []
        for name, days in history.items():
            days = days[-6:]
            if len(days) < 3 or name in pending:
                continue
            interval = (days[-1] - days[0]).days / (len(days) - 1)
            since = (today - days[-1]).days
            # 間隔の3倍を過ぎたら、もう買わない物とみなす
            if interval >= 2 and interval * 0.85 <= since <= interval * 3:
                result.append({"name": name, "since": since, "interval": round(interval)})
        return result

    # 持ち物
    def belongings(self):
        return self._all("SELECT * FROM belongings ORDER BY id")

    # 予定とやること
    def tasks(self):
        return self._all("SELECT * FROM tasks ORDER BY done, date IS NULL, date, time IS NULL, time, id")

    def add_task(self, title, day=None, time=None):
        self._run("INSERT INTO tasks(title, date, time) VALUES(?,?,?)", title, day, time)

    def set_task_done(self, task_id):
        return self._run("UPDATE tasks SET done=1 WHERE id=?", task_id)

    def mark_reminded(self, task_id):
        return self._run("UPDATE tasks SET reminded=1 WHERE id=? AND reminded=0", task_id) == 1

    # 設定
    def instructions(self):
        rows = self._all("SELECT value FROM settings WHERE key='instructions'")
        return rows[0]["value"] if rows else ""

    def set_instructions(self, text):
        self._run("INSERT OR REPLACE INTO settings(key, value) VALUES('instructions', ?)", text)

    # 覚えたこと
    def memories(self):
        return self._all("SELECT * FROM memories ORDER BY id")

    def add_memory(self, text):
        return self._run("INSERT OR IGNORE INTO memories(text) VALUES(?)", text)

    def set_memory_category(self, memory_id, category):
        self._run("UPDATE memories SET category=? WHERE id=?", category, memory_id)

    def split_memory(self, memory, items):
        """長い記憶を、短い項目 (文章, 分類) に置き換える。"""
        self.delete_memory(memory["id"])
        for text, category in items:
            self._run("INSERT OR IGNORE INTO memories(text, category, tidy) VALUES(?,?,1)", text, category)

    def delete_memory(self, memory_id):
        # 要約に入っていた記憶を消したら、要約は作り直す
        if memory_id <= self.profile()[1]:
            self._run("DELETE FROM profile")
        return self._run("DELETE FROM memories WHERE id=?", memory_id)

    def profile(self):
        """(まとめの文章, まとめに入っている最後の記憶の番号)"""
        rows = self._all("SELECT text, upto FROM profile")
        return (rows[0]["text"], rows[0]["upto"]) if rows else ("", 0)

    def set_profile(self, text, upto):
        self._run("INSERT OR REPLACE INTO profile(id, text, upto) VALUES(1, ?, ?)", text, upto)

    # 買い物
    def shopping(self):
        return self._all("SELECT * FROM shopping ORDER BY done, id")

    def add_shopping(self, name):
        self._run("INSERT INTO shopping(name) VALUES(?)", name)

    def set_shopping_done(self, item_id, done):
        return self._run("UPDATE shopping SET done=? WHERE id=?", int(done), item_id)

    # 定期的な家事
    def chores(self, today):
        result = []
        for c in self._all("SELECT * FROM chores"):
            if c["last_done"]:
                due = date.fromisoformat(c["last_done"]) + timedelta(c["interval_days"])
            else:
                due = today
            c["days_left"] = (due - today).days
            result.append(c)
        return sorted(result, key=lambda c: c["days_left"])

    def add_chore(self, name, interval_days, last_done=None):
        self._run("INSERT INTO chores(name, interval_days, last_done) VALUES(?,?,?)",
                  name, interval_days, last_done and last_done.isoformat())

    def finish_chore(self, item_id, today):
        return self._run("UPDATE chores SET last_done=? WHERE id=?",
                         today.isoformat(), item_id)

    # ゴミの日
    def garbage(self):
        rows = self._all("SELECT * FROM garbage ORDER BY id")
        for r in rows:
            r["weekdays"], r["weeks"] = _ints(r["weekdays"]), _ints(r["weeks"])
        return rows

    def add_garbage(self, name, weekdays, weeks):
        join = lambda xs: ",".join(map(str, sorted(set(xs))))
        self._run("INSERT INTO garbage(name, weekdays, weeks) VALUES(?,?,?)",
                  name, join(weekdays), join(weeks))

    def garbage_on(self, day):
        return [g["name"] for g in self.garbage()
                if collects_on(g["weekdays"], g["weeks"], day)]

    # 通知
    def message(self, today):
        """今日知らせることを文章にする。何もなければ空文字。"""
        lines = []
        open_tasks = [t for t in self.tasks() if not t["done"] and t["date"]]
        for label, day in (("今日", today), ("明日", today + timedelta(1))):
            if items := [f"{t['time'] or ''} {t['title']}".strip() for t in open_tasks
                         if t["date"] == day.isoformat()]:
                lines.append(f"📅 {label}の予定: {'、'.join(items)}")
        if late := [t["title"] for t in open_tasks if t["date"] < today.isoformat()]:
            lines.append(f"⚠️ まだ終わっていないこと: {'、'.join(late)}")
        for label, day in (("今日", today), ("明日", today + timedelta(1))):
            if names := self.garbage_on(day):
                lines.append(f"🗑 {label}のゴミ: {'、'.join(names)}")
        if due := [c["name"] for c in self.chores(today) if c["days_left"] <= 0]:
            lines.append(f"🧹 そろそろやる家事: {'、'.join(due)}")
        soon = (today + timedelta(3)).isoformat()
        if mails := [f"{m['title']}({m['due']})" for m in self.mails()
                     if m["due"] and not m["done"] and m["due"] <= soon]:
            lines.append(f"📄 期限が近い書類: {'、'.join(mails)}")
        if items := [i["name"] for i in self.running_out(today)]:
            lines.append(f"🧴 そろそろ切れそう: {'、'.join(items)}")
        return "\n".join(lines)

    def claim_notification(self, slot):
        """その回の通知権を取る。取れたら True(再起動しても二重に送らない)。"""
        return self._run("INSERT OR IGNORE INTO sent(day) VALUES(?)", slot) == 1

