import React, { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  LibraryBig,
  LayoutDashboard,
  Compass,
  Layers3,
  Plug,
  LogOut,
  Search,
  RefreshCw,
  ArrowDownToLine,
  BookOpenCheck,
  Copy,
  TriangleAlert,
  ChevronRight,
  ChevronLeft,
  ArrowRight,
  Menu,
  X,
  KeyRound,
  Activity,
  CloudDownload,
  BookOpen,
  Upload,
  Inbox,
  LoaderCircle,
  ListFilter,
} from "lucide-react";
import "@fontsource-variable/inter/index.css";
import "./style.css";

const pages = {
  overview: ["Overview", LayoutDashboard],
  discover: ["Discover", Compass],
  requests: ["Requests", Layers3],
  connections: ["Connections", Plug],
};
const statuses = {
  review: "Needs review",
  queued: "Queued",
  submitting: "Verifying transfer",
  downloading: "Downloading",
  importing: "Importing",
  duplicate: "Duplicate",
  imported: "Imported",
};
const filters = {
  all: "All requests",
  active: "In progress",
  imported: "Imported",
  review: "Needs review",
  duplicate: "Duplicates",
};
const services = {
  prowlarr: ["Prowlarr", "Indexer access", Search],
  qbit: ["qBittorrent", "Download client", CloudDownload],
  calibre: ["Calibre", "Content Server", BookOpen],
};
const metrics = [
  ["active", ArrowDownToLine],
  ["imported", BookOpenCheck],
  ["review", TriangleAlert],
  ["duplicate", Copy],
];
const date = (stamp, full = false) =>
  new Date(stamp * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...(full ? { year: "numeric" } : {}),
  });
async function api(action, data = {}) {
  if (location.protocol !== "https:")
    throw Error("Open the dashboard over HTTPS.");
  const upload = action === "upload";
  const response = await fetch("/discover/api/" + action, {
    method: "POST",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: {
      "X-LocalShelf-UI": "1",
      "Content-Type": upload ? "application/octet-stream" : "application/json",
      ...(upload ? { "X-File-Name": encodeURIComponent(data.name) } : {}),
    },
    body: upload ? data : JSON.stringify(data),
    signal: AbortSignal.timeout(upload ? 300000 : 95000),
  });
  if (upload && response.status === 413)
    throw Error("File exceeds the server upload limit. Use the inbox folder.");
  if (response.status === 401) {
    const error = Error(
      action === "login"
        ? "Check your administrator password."
        : "Please sign in again.",
    );
    error.status = 401;
    throw error;
  }
  if (!response.headers.get("content-type")?.includes("application/json"))
    throw Error("Check the connector URL and proxy.");
  const result = await response.json();
  if (!response.ok)
    throw Error(
      result.error || "The connector could not complete this action.",
    );
  return result;
}
function Brand() {
  return (
    <div className="brand">
      <LibraryBig size={34} strokeWidth={1.8} />
      Local Shelf
    </div>
  );
}
function Artwork() {
  return (
    <svg className="art" viewBox="0 0 288 184" aria-hidden="true">
      <circle cx="181" cy="61" r="36" fill="#efc475" />
      <path d="M0 96 Q61 42 120 90 T288 57 V184 H0" fill="#52786b" />
      <path d="M0 112 Q77 80 153 107 T288 78 V184 H0" fill="#355e52" />
      <path d="M0 143 Q60 110 141 128 T288 102 V184 H0" fill="#21493f" />
      <g stroke="#b9d0ae" strokeWidth="1.3" fill="none">
        <path d="M144 172 Q86 153 14 158 L14 105 Q92 97 144 151 Q191 96 274 105 V158 Q211 151 144 172Z" />
        <path d="M144 172 V151 M21 105 L21 95 Q106 88 144 151 Q185 86 267 95 V105 M14 125 Q87 113 144 166 Q198 112 274 125 M14 140 Q98 126 144 169 Q200 128 274 140 M144 172 Q68 160 6 168 V115 H14 M144 172 Q220 160 282 168 V115 H274" />
        <path d="M68 45 q5 -2 10 5 q5 -8 13 -7 M97 32 q5 -1 8 4 q4 -6 9 -5" />
      </g>
    </svg>
  );
}
function Login({ enter }) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function submit(e) {
    e.preventDefault();
    const password = e.target.elements.password.value;
    if (!password) return;
    setBusy(true);
    setError("");
    try {
      await api("login", { password });
      const data = await api("dashboard", { limit: 7 });
      enter({ data });
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }
  return (
    <main className="login">
      <section>
        <aside>
          <Brand />
          <Artwork />
        </aside>
        <form onSubmit={submit}>
          <div className="eyebrow">Management dashboard</div>
          <h1>Welcome back</h1>
          <p>Sign in to manage book requests and Kindle access.</p>
          <label htmlFor="password">Administrator password</label>
          <div className="input">
            <KeyRound />
            <input
              id="password"
              name="password"
              type="password"
              placeholder="Enter password"
              required
              autoComplete="current-password"
            />
          </div>
          {error && <p role="alert">{error}</p>}
          <button className="primary" disabled={busy}>
            {busy ? "Connecting…" : "Sign in"}
            <ArrowRight />
          </button>
          <small>You stay signed in on this browser for up to 12 hours.</small>
        </form>
      </section>
    </main>
  );
}
function Badge({ status }) {
  return (
    <span className={"badge " + status}>
      <i />
      {statuses[status] || status}
    </span>
  );
}
function Book({ title }) {
  const color = [...title].reduce((a, c) => a + c.charCodeAt(0), 0) % 6;
  return (
    <span aria-hidden="true" className={"book tone" + color}>
      <i />
    </span>
  );
}
function Empty({ title, text, action }) {
  return (
    <div className="empty">
      <Inbox size={32} />
      <h3>{title}</h3>
      <p>{text}</p>
      {action}
    </div>
  );
}
function Spinner() {
  return <LoaderCircle className="spin" />;
}
function Dialog({ children, close }) {
  const ref = useRef(null);
  useEffect(() => {
    ref.current.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-labelledby="dialog-title"
    >
      <button aria-label="Close" className="icon dismiss" onClick={close}>
        <X />
      </button>
      {children}
    </dialog>
  );
}
function KindleKey({ enabled, call, refresh }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function change(action) {
    if (
      enabled &&
      !window.confirm(
        "The current Kindle key will stop working immediately. Continue?",
      )
    )
      return;
    setBusy(true);
    setError("");
    try {
      const result = await call("kindle-key", { action });
      setKey(result.key || "");
      refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel device-key">
      <header>
        <h2>Kindle API key</h2>
      </header>
      <p>
        One key allows search, book requests and shared request history.
        Dashboard controls stay private.
      </p>
      <div>
        <button
          className="primary"
          disabled={busy}
          onClick={() => change("generate")}
        >
          <KeyRound />
          {enabled ? "Replace key" : "Generate key"}
        </button>
        {enabled && (
          <button
            className="secondary"
            disabled={busy}
            onClick={() => change("revoke")}
          >
            Revoke key
          </button>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
      {key && (
        <Dialog close={() => setKey("")}>
          <h2 id="dialog-title">Your Kindle API key</h2>
          <p>
            Save this key privately now. It appears only once. Enter it in Local
            Shelf → Discover on your Kindle.
          </p>
          <code>{key}</code>
          <footer>
            <button className="primary" onClick={() => setKey("")}>
              Done
            </button>
          </footer>
        </Dialog>
      )}
    </section>
  );
}
function App({ session, expire }) {
  const fileInput = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [page, setPage] = useState(() => {
    const name = location.hash.slice(1);
    return Object.hasOwn(pages, name) ? name : "overview";
  }),
    [group, setGroup] = useState("all"),
    [num, setNum] = useState(1);
  const [query, setQuery] = useState(""),
    [term, setTerm] = useState(""),
    [data, setData] = useState(session.data);
  const [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [selected, select] = useState(null);
  const [pending, setPending] = useState(""),
    [checks, setChecks] = useState({}),
    [mobile, setMobile] = useState(false);
  const [loading, setLoading] = useState(false),
    [results, setResults] = useState(null),
    [phrase, setPhrase] = useState("");
  const [source, setSource] = useState("Both");
  const releases = results?.items.filter(
    (item) => source === "Both" || (item.source || "Prowlarr") === source,
  ) ?? [];
  const failures = results?.failed?.filter(
    (name) => source === "Both" || name.startsWith(source),
  ) ?? [];
  const [revision, setRevision] = useState(0);
  const [last, setLast] = useState(Date.now()),
    searchId = useRef(0);
  const limit = page === "overview" ? 7 : 12;
  const refresh = () => setRevision((n) => n + 1);
  const call = async (route, args) => {
    try {
      return await api(route, args);
    } catch (err) {
      if (err.status === 401) expire();
      throw err;
    }
  };
  useEffect(() => {
    const t = setTimeout(() => {
      setTerm(query);
      setNum(1);
    }, 250);
    return () => clearTimeout(t);
  }, [query]);
  useEffect(() => {
    let alive = true,
      timer;
    async function load(manual) {
      if (manual) setLoading(true);
      try {
        const r = await call("dashboard", {
          page: num,
          limit,
          query: term,
          group,
        });
        if (alive) {
          setData(r);
          setLast(Date.now());
          setError("");
        }
      } catch (e) {
        if (alive) setError(e.message);
      } finally {
        if (alive) {
          setLoading(false);
          timer = setTimeout(() => load(false), 15000);
        }
      }
    }
    load(true);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [page, group, num, term, revision]);
  useEffect(() => {
    if (notice) {
      const t = setTimeout(() => setNotice(""), 5000);
      return () => clearTimeout(t);
    }
  }, [notice]);
  async function logout() {
    try {
      await call("logout");
      history.replaceState(null, "", location.pathname);
      expire();
    } catch (err) {
      if (err.status !== 401) setNotice("Sign out failed. Try again.");
    }
  }
  function go(p, filter = "all") {
    history.replaceState(null, "", "#" + p);
    setPending("");
    searchId.current++;
    setPage(p);
    setQuery("");
    setTerm("");
    setNum(1);
    setGroup(filter);
    setMobile(false);
    select(null);
    window.scrollTo(0, 0);
  }
  async function uploadBook(e) {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file || uploading) return;
    if (!/\.(epub|pdf)$/i.test(file.name) || !file.size || file.size > 256 * 1024 * 1024)
      return setNotice("Choose an EPUB or PDF up to 256 MiB.");
    setUploading(true);
    try {
      const result = await call("upload", file);
      setNotice(result.note || (result.existing || result.status === "duplicate"
        ? "This book has already been imported."
        : "Book imported into Calibre."));
    } catch (err) {
      setNotice(err.message + " Check Requests before retrying.");
    } finally {
      setUploading(false);
      refresh();
    }
  }
  async function check(name) {
    setChecks((c) => ({ ...c, [name]: true }));
    try {
      const r = await call("check", { service: name });
      setData((d) => ({ ...d, checks: { ...d.checks, [name]: r } }));
      refresh();
    } catch (e) {
      setNotice(e.message);
    } finally {
      setChecks((c) => ({ ...c, [name]: false }));
    }
  }
  async function discover(e) {
    e.preventDefault();
    const q = phrase.trim();
    if (q.length < 2) return;
    const sequence = ++searchId.current;
    setSource("Both");
    setPending("search");
    setResults(null);
    try {
      let cursor;
      const items = [];
      do {
        const r = await call("search", { mode: "options", query: q, cursor });
        if (sequence !== searchId.current) return;
        items.push(...r.items);
        setResults({ ...r, items: [...items], q });
        cursor = r.more ? r.cursor : null;
      } while (cursor);
    } catch (err) {
      setNotice(err.message);
    } finally {
      if (sequence === searchId.current) setPending("");
    }
  }
  async function action(route) {
    if (route === "delete" && !window.confirm(
      'Delete “' + selected.title + '” from Local Shelf history? This cannot be undone. Books, files and qBittorrent transfers will stay in place.',
    )) return;
    searchId.current++;
    setPending("action");
    try {
      const r = await call(route, { id: selected.id, retry_id: selected.retryId });
      if (route === "delete") {
        select(null);
        setNotice("Request deleted from history.");
        refresh();
        return;
      }
      if (r.retry_available) {
        select({ ...selected, retryId: r.id, error: r.note || "" });
        return;
      }
      setNotice(
        route === "recheck"
          ? selected.direct
            ? "Direct download queued again."
            : "Recheck queued. No new download was sent."
          : r.note || "Request status: " + statuses[r.status],
      );
      go("requests");
      refresh();
    } catch (err) {
      select({ ...selected, error: err.message });
    } finally {
      setPending("");
    }
  }
  const discoverButton = (
    <button className="primary" onClick={() => go("discover")}>
      <Search /> Discover books
    </button>
  );
  const status =
    data.worker === "retrying"
      ? "Retrying transfers"
      : data.worker === "starting"
        ? "Starting worker"
        : "Worker running";
  const pageCount = Math.max(1, Math.ceil(data.total / limit));
  const connections = (detail) => (
    <section className="panel">
      <header>
        <h2>Connections</h2>
        {detail ? (
          <button
            className="secondary"
            disabled={Object.values(checks).some(Boolean)}
            onClick={() => Object.keys(services).forEach(check)}
          >
            Check all
          </button>
        ) : (
          <button className="text" onClick={() => go("connections")}>
            Manage <ChevronRight />
          </button>
        )}
      </header>
      {Object.entries(services).map(([key, [name, sub, Icon]]) => {
        const c = data.checks[key];
        return (
          <div className={"service " + (detail ? "detail" : "")} key={key}>
            <span className={"serviceMark " + key}>
              <Icon size={19} />
            </span>
            <div className="grow">
              <strong>{name}</strong>
              <small>{sub}</small>
              {detail && c && (
                <small>
                  {c.message} · {date(c.checked)}
                </small>
              )}
            </div>
            {checks[key] ? (
              <Spinner />
            ) : (
              <span className={"check " + (c ? (c.ok ? "ok" : "bad") : "")}>
                {c ? (c.ok ? "Verified" : "Failed") : "Untested"}
              </span>
            )}
            {detail && (
              <button
                className="secondary"
                onClick={() => check(key)}
                disabled={checks[key]}
              >
                Check
              </button>
            )}
          </div>
        );
      })}
    </section>
  );
  const table = (
    <section className="panel table">
      <header>
        <h2>{page === "overview" ? "Recent requests" : "Request history"}</h2>
        {page === "overview" ? (
          <button className="text" onClick={() => go("requests")}>
            View all <ArrowRight />
          </button>
        ) : (
          <small>
            {data.total} {data.total === 1 ? "result" : "results"}
          </small>
        )}
      </header>
      {page === "requests" && (
        <div className="toolbar">
          <div className="input grow">
            <Search />
            <input
              aria-label="Filter by title"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter by title…"
              maxLength={160}
            />
          </div>
          <div className="input">
            <ListFilter />
            <select
              aria-label="Request status"
              value={group}
              onChange={(e) => {
                setGroup(e.target.value);
                setNum(1);
              }}
            >
              {Object.entries(filters).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}
      {data.items.length ? (
        <>
          <div className="row labels">
            <span>Release</span>
            <span>Status</span>
            <span>Requested</span>
            <span />
          </div>
          {data.items.map((b) => (
            <button key={b.id} className="row job" onClick={() => select(b)}>
              <span className="name">
                <Book title={b.title} />
                <span>{b.title}</span>
              </span>
              <span>
                {b.status === "downloading" && !b.direct ? (
                  <span className="transfer">
                    <progress value={b.progress} max="100" />
                    {b.progress}%
                  </span>
                ) : (
                  <Badge status={b.status} />
                )}
              </span>
              <span className="date">{date(b.created)}</span>
              <ChevronRight />
            </button>
          ))}
        </>
      ) : loading ? (
        <div className="empty">
          <Spinner />
        </div>
      ) : (
        <Empty
          title={
            data.counts.all ? "No matching requests" : "Your shelf starts here"
          }
          text={
            data.counts.all
              ? "Try a different title or status."
              : "Find a release and confirm it to start your first request."
          }
          action={!data.counts.all && discoverButton}
        />
      )}
      {page === "requests" && (
        <footer>
          <span>
            Page {data.page} of {pageCount}
          </span>
          <button
            className="icon"
            aria-label="Previous page"
            disabled={data.page <= 1 || loading}
            onClick={() => setNum(data.page - 1)}
          >
            <ChevronLeft />
          </button>
          <button
            className="icon"
            aria-label="Next page"
            disabled={data.page >= pageCount || loading}
            onClick={() => setNum(data.page + 1)}
          >
            <ChevronRight />
          </button>
        </footer>
      )}
    </section>
  );
  return (
    <div className="shell">
      {mobile && (
        <button
          aria-label="Dismiss navigation"
          className="scrim"
          onClick={() => setMobile(false)}
        />
      )}
      <aside className={"side " + (mobile ? "open" : "")}>
        <Brand />
        <nav>
          {Object.entries(pages).map(([key, [name, Icon]]) => (
            <button
              key={key}
              aria-current={page === key ? "page" : undefined}
              onClick={() => go(key)}
            >
              <Icon />
              {name}
              {key === "requests" && data.counts.review > 0 && (
                <span className="count">{data.counts.review}</span>
              )}
            </button>
          ))}
        </nav>
        <Artwork />
        <button className="logout" onClick={logout}>
          <LogOut /> Sign out
        </button>
      </aside>
      <main className="workspace">
        <div className="top">
          <button
            aria-label="Open navigation"
            className="hamburger icon"
            onClick={() => setMobile(true)}
          >
            <Menu />
          </button>
          <span className="worker">
            <i className={error || data.worker !== "running" ? "warn" : ""} />
            {error ? "Connection interrupted" : status}
          </span>
          <small>
            Updated{" "}
            {new Date(last).toLocaleTimeString(undefined, {
              hour: "numeric",
              minute: "2-digit",
            })}
          </small>
          <button
            className="icon"
            aria-label="Refresh dashboard"
            onClick={refresh}
          >
            {loading ? <Spinner /> : <RefreshCw />}
          </button>
        </div>
        <div className="content">
          <div className="heading">
            <h1>{pages[page][0]}</h1>
            <div className="bookActions">
              <input type="file" hidden ref={fileInput} accept=".epub,.pdf" onChange={uploadBook} />
              <button className="secondary" disabled={uploading}
                onClick={() => fileInput.current.click()}>
                {uploading ? <Spinner /> : <Upload size={16} />}
                {uploading ? "Importing…" : "Import book"}
              </button>
              {page !== "discover" && discoverButton}
            </div>
          </div>
          {error && (
            <p role="alert">{error} Displaying the last successful update.</p>
          )}
          {page === "overview" && (
            <>
              <div className="metrics">
                {metrics.map(([key, Icon]) => (
                  <button
                    key={key}
                    className={"metric " + key}
                    onClick={() => go("requests", key)}
                  >
                    <span className="metricIcon">
                      <Icon />
                    </span>
                    <span>{filters[key]}</span>
                    <b>{data.counts[key]}</b>
                  </button>
                ))}
              </div>
              <div className="columns">
                {table}
                <div className="rail">
                  {connections(false)}
                  <section className="panel note">
                    <div>
                      <Activity /> <h2>Import queue</h2>
                    </div>
                    <p>
                      {data.counts.review
                        ? "Some requests need attention. Check the import notes before trying again."
                        : "Completed books are imported into Calibre. Torrents stay in qBittorrent for seeding."}
                    </p>
                    <button
                      className="text"
                      onClick={() =>
                        go("requests", data.counts.review ? "review" : "active")
                      }
                    >
                      {data.counts.review
                        ? "Review requests"
                        : "View in progress"}{" "}
                      <ArrowRight />
                    </button>
                  </section>
                </div>
              </div>
            </>
          )}
          {page === "requests" && table}
          {page === "connections" && (
            <>
              <p className="intro">
                Run read-only checks against the services configured on your
                server. Checks never queue a download or import a book.
              </p>
              {connections(true)}
              <KindleKey
                enabled={data.kindle_enabled}
                call={call}
                refresh={refresh}
              />
              <p className="intro">
                Change endpoints and credentials in your Unraid deployment.
                Checks reset when the connector restarts.
              </p>
            </>
          )}
          {page === "discover" && (
            <>
              <form className="lookup panel" onSubmit={discover}>
                <div className="input grow">
                  <Search />
                  <input
                    value={phrase}
                    onChange={(e) => setPhrase(e.target.value)}
                    aria-label="Search releases"
                    placeholder="Search by title or author"
                    required
                    minLength={2}
                    maxLength={160}
                  />
                </div>
                <button
                  className="primary"
                  disabled={!!pending || phrase.trim().length < 2}
                >
                  {pending === "search" ? <Spinner /> : null}Search
                </button>
              </form>
              <section className="panel">
                <header>
                  <h2>
                    {results
                      ? "Results for “" + results.q + "”"
                      : "Search releases"}
                  </h2>
                  {results && (
                    <small>
                      {releases.length}{" "}
                      {releases.length === 1 ? "release" : "releases"}
                    </small>
                  )}
                </header>
                {results && (
                  <div className="sourceFilter" role="group" aria-label="Filter by source">
                    {["Both", "Z-Library", "Prowlarr"].map((name) => (
                      <button key={name} aria-pressed={source === name}
                        onClick={() => setSource(name)}>{name}</button>
                    ))}
                  </div>
                )}
                {failures.length > 0 && (
                  <p role="alert">Unavailable: {failures.join(", ")}</p>
                )}
                {releases.length ? (
                  releases.map((b) => (
                    <button
                      key={b.id}
                      className="release"
                      onClick={() => select({ ...b, release: true })}
                    >
                      <Book title={b.title} />
                      <span className="grow">
                        <strong>{b.filename || b.title}</strong>
                        <small>
                          <span className="badge">
                            {b.source || "Prowlarr"}
                          </span>{" "}
                          {b.indexer || b.author} ·{" "}
                          {b.size
                            ? (b.size / 1048576).toFixed(1) + " MiB"
                            : "Size unknown"}{" "}
                          ·{" "}
                          {b.source === "Z-Library"
                            ? b.format.toUpperCase()
                            : b.seeders + " seeds"}
                        </small>
                      </span>
                      <ChevronRight />
                    </button>
                  ))
                ) : (
                  <Empty
                    title={
                      pending === "search"
                        ? "Searching indexers…"
                        : results
                          ? "No eligible releases"
                          : "Find your next book"
                    }
                    text={
                      results
                        ? "Try another title or check your configured indexers."
                        : "Search configured sources and select one authorized release to review before requesting."
                    }
                  />
                )}
              </section>
            </>
          )}
        </div>
      </main>
      {selected && (
        <Dialog
          close={() => {
            if (pending !== "action") select(null);
          }}
        >
          <div className="eyebrow">
            {selected.release ? "Confirm request" : "Request details"}
          </div>
          <h2 id="dialog-title">{selected.title}</h2>
          {selected.release ? (
            <p>
              {selected.filename || selected.title} ·{" "}
              {selected.source || "Prowlarr"} ·{" "}
              {selected.size
                ? (selected.size / 1048576).toFixed(1) + " MiB"
                : "Size unknown"}
              .
              {selected.retryId
                ? " The previous transfer was not confirmed. Local Shelf will check the tag first and only submit again if it is missing."
                : selected.source === "Z-Library"
                ? " Download directly and import into Calibre?"
                : " Send to qBittorrent for download and automatic Calibre import?"}
            </p>
          ) : (
            <>
              <Badge status={selected.status} />
              <p>Requested {date(selected.created, true)}</p>
              <p>
                {selected.local_file ? "Local file import" : selected.direct ? (
                  "Z-Library direct download"
                ) : (
                  <>
                    qBittorrent tag <code>ls-{selected.id}</code>
                  </>
                )}
              </p>
              {selected.status === "downloading" && !selected.direct && (
                <p>Downloaded {selected.progress}%</p>
              )}
              {selected.note && <p className="reason">{selected.note}</p>}
              {selected.status === "review" && !selected.local_file && (
                <p>
                  {selected.direct
                    ? "Check Calibre first. Retrying downloads this file again and may import it."
                    : "Recheck looks for an existing transfer and may retry its import. If the transfer is missing, search for the same release in Discover and select it again to confirm a retry."}
                </p>
              )}
            </>
          )}
          {selected.error && <p role="alert">{selected.error}</p>}
          <footer>
            {!selected.release && ["review", "imported", "duplicate"].includes(selected.status) && (
              <button
                className="delete-request"
                disabled={pending === "action"}
                onClick={() => action("delete")}
              >
                Delete request
              </button>
            )}
            <button
              className="secondary"
              disabled={pending === "action"}
              onClick={() => select(null)}
            >
              Close
            </button>
            {(selected.release || (selected.status === "review" && !selected.local_file)) && (
              <button
                disabled={pending === "action"}
                className="primary"
                onClick={() => action(selected.release ? "request" : "recheck")}
              >
                {pending === "action" ? <Spinner /> : null}
                {selected.retryId
                  ? "Retry missing transfer"
                  : selected.release
                  ? "Request book"
                  : selected.direct
                    ? "Retry download"
                    : "Recheck transfer"}
              </button>
            )}
          </footer>
        </Dialog>
      )}
      {notice && (
        <div role="status" className="toast">
          {notice}
          <button
            className="icon"
            aria-label="Dismiss"
            onClick={() => setNotice("")}
          >
            <X />
          </button>
        </div>
      )}
    </div>
  );
}
function Root() {
  const [session, set] = useState();
  const [error, setError] = useState("");
  async function restore() {
    setError("");
    try {
      set({ data: await api("dashboard", { limit: 7 }) });
    } catch (err) {
      if (err.status === 401) set(null);
      else setError(err.message);
    }
  }
  useEffect(() => { restore(); }, []);
  if (session === undefined)
    return (
      <main className="login">
        <section>
          {error || "Checking session…"}
          {error && <button onClick={restore}>Retry</button>}
        </section>
      </main>
    );
  return session ? (
    <App session={session} expire={() => set((s) => s === session ? null : s)} />
  ) : (
    <Login enter={set} />
  );
}
createRoot(document.getElementById("root")).render(<Root />);
