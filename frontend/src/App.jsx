import { useEffect, useState } from "react";
import { CircleAlert, Inbox, LayoutDashboard, Mail, Send } from "lucide-react";
import Outreach from "./Outreach.jsx";

const navigation = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard, description: "Live send summary, sender breakdown, and filterable log in one place." },
  { id: "accounts", label: "Gmail accounts", icon: Mail, description: "Connect and test the mailboxes you are authorized to use." },
  { id: "campaigns", label: "Campaigns", icon: Send, description: "Prepare and review personalized emails for opted-in contacts." },
  { id: "inbox", label: "Inbox", icon: Inbox, description: "Read recent emails across all connected Gmail accounts and reply directly." },
];

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Unable to finish the request.");
  return data;
}

function Sidebar({ page, setPage, cloud, onLogout }) {
  return <aside className="flex flex-col bg-forest px-4 py-4 text-white lg:sticky lg:top-0 lg:h-screen lg:px-5 lg:py-7">
    <div className="flex items-center gap-3 px-1 lg:px-2">
      <span className="grid size-10 place-items-center rounded-xl bg-lime text-forest"><Mail size={20} /></span>
      <span><span className="block text-lg font-semibold tracking-tight">Agency Mail</span><span className="block text-xs text-white/70">{cloud ? "Cloud workspace" : "Live Gmail"}</span></span>
    </div>
    <nav aria-label="Workspace" className="mt-4 flex gap-1 overflow-auto lg:mt-11 lg:flex-col">
      {navigation.map(({ id, label, icon: Icon }) => <button key={id} type="button"
        onClick={() => setPage(id)} aria-current={id === page ? "page" : undefined}
        className={"flex min-h-10 items-center gap-3 rounded-lg px-3 text-left text-sm font-medium whitespace-nowrap " +
          (id === page ? "bg-white/12 text-lime" : "text-white/75 hover:bg-white/8 hover:text-white")}>
        <Icon size={17} /> {label}
      </button>)}
    </nav>
    <div className="mt-auto hidden rounded-xl border border-white/13 px-3.5 py-3 lg:flex lg:flex-col lg:gap-2">
      <div className="flex items-center gap-3">
        <Mail className="text-lime" size={18} aria-hidden="true" />
        <div><p className="text-sm font-semibold">Live Gmail</p>
          <p className="mt-0.5 text-xs text-white/65">{cloud ? "Vercel + Supabase" : "Real sending after approval"}</p></div>
      </div>
      {cloud && <button type="button" onClick={onLogout} className="mt-1 rounded-lg bg-white/10 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-white/20">Sign out</button>}
    </div>
  </aside>;
}

export default function App() {
  const [data, setData] = useState(null);
  const [page, setPage] = useState("dashboard");
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [password, setPassword] = useState("");
  const currentPage = navigation.find((item) => item.id === page) ?? navigation[0];

  async function load() {
    const fresh = await request("/api/state");
    setData(fresh);
    return fresh;
  }

  async function login(event) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    try {
      await request("/api/login", { method: "POST", body: JSON.stringify({ password }) });
      setPassword("");
      await load();
    } catch (error) {
      setNotice({ error: true, text: error.message });
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    await request("/api/logout", { method: "POST" });
    await load();
  }

  useEffect(() => { load().catch((error) => setNotice({ error: true, text: error.message })); }, []);

  if (data?.cloud && !data?.authenticated) {
    return <main className="grid min-h-screen place-items-center bg-canvas p-4">
      <form className="panel w-full max-w-sm p-6" onSubmit={login}>
        <div className="mb-4 flex items-center gap-3">
          <span className="grid size-10 place-items-center rounded-xl bg-lime text-forest"><Mail size={20} /></span>
          <div><h1 className="text-lg font-semibold">Agency Mail</h1><p className="text-xs text-muted">Cloud workspace sign in</p></div>
        </div>
        {notice?.error && <p role="alert" className="mb-3 rounded-lg bg-rose-100 p-3 text-sm text-rose-900">{notice.text}</p>}
        <label className="grid gap-1 text-sm font-semibold">Dashboard password
          <input type="password" required className="input font-normal" value={password}
            onChange={(event) => setPassword(event.target.value)} placeholder="Enter APP_ADMIN_PASSWORD" />
        </label>
        <button type="submit" disabled={busy} className="button primary mt-4 w-full">Sign in</button>
      </form>
    </main>;
  }

  return <div className="min-h-screen lg:grid lg:grid-cols-[224px_minmax(0,1fr)]">
    <Sidebar page={page} setPage={setPage} cloud={Boolean(data?.cloud)} onLogout={logout} />
    <main className="mx-auto w-full max-w-[1520px] px-4 pt-6 pb-10 sm:px-7 lg:px-9 lg:pt-8">
      <header className="mb-6">
        <p className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-mint px-2.5 py-1 text-xs font-semibold text-pine lg:hidden">
          <Mail size={13} /> Live Gmail
        </p>
        <h1 className="font-display text-4xl leading-none tracking-tight sm:text-5xl">{currentPage.label}</h1>
        <p className="mt-2.5 text-sm text-muted">{currentPage.description}</p>
      </header>

      {notice?.error && <div role="alert" className="mb-4 flex items-start gap-2 rounded-lg bg-rose-100 px-4 py-3 text-sm text-rose-900">
        <CircleAlert size={17} /> <span>{notice.text}</span>
      </div>}

      <Outreach page={page} token={data?.token} cloud={Boolean(data?.cloud)} showAccounts={() => setPage("accounts")} />
    </main>
  </div>;
}
