"""Fake Firestore for tests: documents, queries, transactions, and the optimistic (real-contention) runner.
One copy, shared by every test that needs a database."""
import threading



class Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self.exists = ref, ref.id, data is not None
        self._data = dict(data) if data is not None else None      # a snapshot: later writes do not show in it

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Ref:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def get(self, transaction=None, timeout=None):
        self.db.timeouts.append(("get", timeout))
        return Snap(self, self.db.docs.get(self.path))

    def set(self, value, timeout=None):
        self.db.timeouts.append(("set", timeout))
        self.db.docs[self.path] = dict(value)

    def update(self, value, timeout=None):
        self.db.timeouts.append(("update", timeout))
        self.db.docs[self.path].update(value)

    def delete(self, timeout=None):
        self.db.timeouts.append(("delete", timeout))
        self.db.docs.pop(self.path, None)


class Query:
    def __init__(self, coll, filters=(), order=None, n=None):
        self.coll, self.filters, self.order, self.n = coll, filters, order, n

    def where(self, field, op, value):
        return Query(self.coll, self.filters + ((field, op, value),), self.order, self.n)

    def order_by(self, field, direction="ASCENDING"):
        return Query(self.coll, self.filters, (field, direction), self.n)

    def limit(self, n):
        return Query(self.coll, self.filters, self.order, n)

    def stream(self, timeout=None):
        self.coll.db.timeouts.append(("stream", timeout))
        rows = self.coll.all()
        for field, op, value in self.filters:
            def ok(d, field=field, op=op, value=value):
                v = d.get(field)
                if op == "==":
                    return v == value
                return v is not None and op == "<=" and v <= value
            rows = [s for s in rows if ok(s.to_dict())]
        if self.order:
            rows.sort(key=lambda s: s.to_dict().get(self.order[0]), reverse=self.order[1] == "DESCENDING")
        return rows[:self.n] if self.n else rows


class Coll(Query):
    def __init__(self, db, name):
        self.db, self.name = db, name
        super().__init__(self)

    def document(self, key=None):
        self.db.auto += 1
        return Ref(self.db, (self.name, key or f"auto{self.db.auto}"))

    def all(self):
        return [Snap(Ref(self.db, p), d) for p, d in list(self.db.docs.items()) if p[0] == self.name]


class Db:
    def __init__(self):
        self.docs = {}
        self.timeouts = []        # (call, timeout) for every Firestore call the flow makes
        self.auto = 0
        self.broken = False

    def collection(self, name):
        return Coll(self, name)

    def count(self, prefix):
        return sum(1 for p in self.docs if p[0].startswith(prefix))

    def rows(self, prefix):
        return [d for p, d in self.docs.items() if p[0].startswith(prefix)]


txn_lock = threading.RLock()


def runner(db, fn):
    if db.broken:
        raise RuntimeError("firestore down")
    with txn_lock:
        return fn(None)



class Txn:
    def __init__(self, db):
        self.db, self.reads, self.writes = db, {}, []

    def set(self, ref, fields):
        self.writes.append(("set", ref, dict(fields)))

    def update(self, ref, fields):
        self.writes.append(("update", ref, dict(fields)))


def optimistic_runner(db, fn):
    """Firestore's contract: the function runs on a snapshot, the writes commit only if nothing it read changed,
    otherwise it runs again. No lock around the function, so two callers really do overlap."""
    for _attempt in range(30):
        txn = Txn(db)
        result = fn(txn)
        with txn_lock:
            if all(db.versions.get(p, 0) == v for p, v in txn.reads.items()):
                for kind, ref, fields in txn.writes:
                    if kind == "set":
                        db.docs[ref.path] = dict(fields)
                    else:
                        db.docs[ref.path].update(fields)
                    db.versions[ref.path] = db.versions.get(ref.path, 0) + 1
                return result
    raise RuntimeError("transaction kept aborting")



def race(n, fn):
    barrier, out = threading.Barrier(n), []

    def go(i):
        barrier.wait()
        out.append(fn(i))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


