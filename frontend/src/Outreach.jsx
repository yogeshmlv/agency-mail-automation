import { useEffect, useRef, useState } from "react";
import { ArrowLeft, CircleCheck, FileText, Inbox, Mail, Plus, RefreshCw, Reply, Shield, UserMinus } from "lucide-react";

const messageState = {
  draft: "Ready to review", approved: "Approved", queued: "Queued", sending: "Sending",
  accepted: "Accepted by Gmail", found_in_sent: "Found in Gmail Sent", uncertain: "Check Gmail Sent",
  suppressed: "Suppressed", skipped: "Skipped after review",
};
const accountState = {
  not_tested: "Test needed", sending: "Send in progress", accepted: "Waiting for reply",
  verified: "Verified", uncertain: "Check Gmail Sent",
};

const campaignDefaults = {
  title: "", account_id: "rotate", business: "", address: "", subject: "",
  body: "Hi {{first_name}},\n\n", signature: "", use_html: true,
  use_ai: false, gemini_api_key: "", permission_confirmed: false,
  source_mode: "file", sheet_url: "", auto_queue: true,
};

async function jsonRequest(path, options) {
  const reply = await fetch("/api/outreach" + path, options);
  const result = await reply.json();
  if (!reply.ok) throw new Error(result.error || "Could not complete the request.");
  return result;
}

function Check({ checked, onChange, children }) {
  return <label className="flex items-start gap-2 text-sm text-muted">
    <input className="mt-0.5 size-4 shrink-0 accent-pine" type="checkbox" checked={checked}
      onChange={(event) => onChange(event.target.checked)} />
    <span>{children}</span>
  </label>;
}

function AccountCard({ account, busy, run, setNotice }) {
  const [testRecipient, setTestRecipient] = useState("");
  const [approved, setApproved] = useState(false);
  const [limit, setLimit] = useState(String(account.daily_limit));
  const status = account.connected ? accountState[account.test_status] : "Disconnected";
  return <article className="panel p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-mint text-pine"><Mail size={18} /></span>
        <div><h2 className="text-base font-semibold break-all">{account.email}</h2><p className="text-sm text-muted">{status}</p></div>
      </div>
      {account.connected && <button type="button" className="button secondary" disabled={busy} onClick={() =>
        run("/disconnect", { id: account.id }, (result) => setNotice(result.email + " disconnected."))
      }>Disconnect</button>}
    </div>
    {account.connected && account.test_status === "not_tested" && <form className="mt-4 grid gap-3" onSubmit={(event) => {
      event.preventDefault();
      run("/test", { id: account.id, recipient: testRecipient, confirmed: approved },
        () => setNotice("Test accepted by Gmail. Open it in the second inbox and reply."));
    }}>
      <label className="text-sm font-semibold">Your internal test recipient
        <input className="input mt-1" type="email" required value={testRecipient}
          onChange={(event) => setTestRecipient(event.target.value)} placeholder="tester@yourcompany.com" />
      </label>
      <Check checked={approved} onChange={setApproved}>This recipient agreed to receive and reply to one setup test.</Check>
      <button type="submit" className="button primary justify-self-start" disabled={busy || !approved}>Send real test email</button>
    </form>}
    {account.connected && account.test_status === "accepted" && <div className="mt-3 grid gap-2">
      <p className="text-sm text-muted">Reply from {account.test_recipient}, then check Gmail here.</p>
      <button type="button" className="button primary justify-self-start" disabled={busy} onClick={() =>
        run("/check-reply", { id: account.id }, (result) => setNotice(result.status === "verified"
          ? "Matched the test reply. This mailbox is ready for approved campaigns."
          : "No matching reply yet. Reply to the original test email and check again."))
      }>Check for test reply</button>
    </div>}
    {account.connected && account.test_status === "verified" &&
      <p className="mt-3 flex items-center gap-2 text-sm font-semibold text-pine"><CircleCheck size={16} /> Test reply verified</p>}
    {account.connected && <form className="mt-4 flex flex-wrap items-end gap-2 border-t border-line pt-3"
      onSubmit={(event) => {
        event.preventDefault();
        run("/sender-limit", { id: account.id, daily_limit: Number(limit) },
          (result) => setNotice("Saved a daily limit of " + result.daily_limit + " attempts for " + account.email + "."));
      }}>
      <label className="grid gap-1 text-sm font-semibold">Daily send limit
        <input className="input w-36" type="number" min="1" max="25" required value={limit}
          onChange={(event) => setLimit(event.target.value)} />
      </label>
      <button className="button secondary" type="submit" disabled={busy || Number(limit) === account.daily_limit}>Save limit</button>
    </form>}
    {account.connected && ["uncertain", "sending"].includes(account.test_status) &&
      <p className="mt-3 text-sm text-muted">Check the Gmail Sent folder to confirm what happened before sending again.</p>}
  </article>;
}

function Accounts({ data, busy, run, setNotice, setError, cloud }) {
  const [file, setFile] = useState(null);
  const connected = data.accounts.filter((account) => account.connected).length;
  async function connect(event) {
    event.preventDefault();
    try {
      if (!file || file.size > 12000) throw new Error("Choose your Google Desktop OAuth client JSON file.");
      const client = JSON.parse(await file.text());
      await run("/connect", { client }, (result) => setNotice(result.email + " connected. Send one internal test to verify it."));
    } catch (error) {
      setError(error instanceof SyntaxError ? "This file is not valid JSON. Choose the file downloaded from Google." : error.message);
    }
  }
  async function connectWeb() {
    try {
      const { url } = await jsonRequest("/oauth/start");
      window.location.href = url;
    } catch (error) {
      setError(error.message);
    }
  }
  return <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
    <div className="grid gap-3">
      <h2 className="font-display text-2xl">Mailboxes <span className="font-sans text-sm font-semibold text-muted">{connected} / {data.limits.accounts}</span></h2>
      {data.accounts.map((account) => <AccountCard key={account.id} account={account} busy={busy} run={run} setNotice={setNotice} />)}
      {!data.accounts.length && <p className="panel p-5 text-sm text-muted">Connect your first Gmail account to get started.</p>}
    </div>
    <section className="panel p-5">
      <h2 className="text-lg font-semibold">Connect Gmail</h2>
      {cloud ? <div className="mt-3 grid gap-3">
        <p className="text-sm text-muted">Sign in with Google to authorize a Gmail mailbox for sending and reply tracking.</p>
        <button className="button primary justify-self-start" disabled={busy} type="button" onClick={connectWeb}>
          <Plus size={16} /> Connect Gmail (Google Sign-In)
        </button>
      </div> : <>
      <p className="mt-2 text-sm text-muted">Choose the Desktop OAuth JSON from your Google Cloud project. Google will open so you can select a mailbox and grant permission.</p>
      <form className="mt-4 grid gap-3" onSubmit={connect}>
        <label className="text-sm font-semibold">Google Desktop OAuth JSON
          <input type="file" required accept="application/json,.json" className="input mt-1"
            onChange={(event) => setFile(event.target.files[0] ?? null)} />
        </label>
        <button className="button primary justify-self-start" disabled={busy || !file} type="submit"><Plus size={16} /> Connect Gmail</button>
        <p className="text-sm text-muted">Use the same file to connect another authorized account. Keep the file on this computer.</p>
        {busy && <p role="status" className="text-sm text-pine">Waiting for Google or processing your request. Check the Google tab if one opened.</p>}
      </form>
      </>}
    </section>
  </div>;
}

function CampaignForm({ accounts, limits, busy, prepare }) {
  const [fields, setFields] = useState(campaignDefaults);
  const [file, setFile] = useState(null);
  const change = (key, value) => setFields((current) => ({ ...current, [key]: value }));
  const input = (label, key, maxLength, placeholder = "") =>
    <label className="grid gap-1 text-sm font-semibold">{label}
      <input className="input font-normal" value={fields[key]} required maxLength={maxLength}
        placeholder={placeholder} onChange={(event) => change(key, event.target.value)} />
    </label>;
  return <section className="panel p-5">
    <h2 className="text-lg font-semibold">Prepare a campaign</h2>
    <p className="mt-2 text-sm text-muted">Import up to {limits.campaign} contacts. Required columns: email, first_name, company (consent, consent_source, personal_note are optional).</p>
      <div className="mt-2 flex flex-wrap gap-3 text-sm font-semibold text-pine">
        <a className="underline underline-offset-2" href="/campaign-contacts.xlsx" download>Download Excel template</a>
        <a className="underline underline-offset-2" href="/campaign-contacts.csv" download>Download CSV template</a>
      </div>
    <form className="mt-4 grid gap-4" onSubmit={(event) => {
      event.preventDefault();
      prepare({
        ...fields,
        account_id: fields.account_id === "rotate" ? "rotate" : Number(fields.account_id),
      }, file);
    }}>
      <div className="grid gap-3 sm:grid-cols-2">
        {input("Campaign name", "title", 100)}
        <label className="grid gap-1 text-sm font-semibold">From Gmail account
          <select required className="input font-normal" value={fields.account_id}
            onChange={(event) => change("account_id", event.target.value)}>
            <option value="rotate">Auto-rotate across all verified accounts</option>
            {accounts.map((account) => <option key={account.id} value={account.id}>{account.email}</option>)}
          </select>
        </label>
        {input("Business name", "business", 150)}
        {input("Business postal address", "address", 300)}
      </div>
      {input("Email subject", "subject", 140, "A quick update for {{company}}")}
      <label className="grid gap-1 text-sm font-semibold">Email message
        <textarea required rows={7} maxLength={4000} className="input resize-y font-normal" value={fields.body}
          onChange={(event) => change("body", event.target.value)} />
      </label>
      <p className="-mt-2 text-sm text-muted">Use {"{{first_name}}"}, {"{{company}}"}, {"{{email}}"}, or {"{{personal_note}}"} for row details, and Spintax like {"{Hi|Hello|Hey}"} for automatic wording variation. The sender address and unsubscribe footer are added automatically.</p>
      <label className="grid gap-1 text-sm font-semibold">Signature (optional)
        <textarea rows={2} maxLength={1000} className="input resize-y font-normal" value={fields.signature}
          placeholder="Best regards,&#10;Your Name · Agency"
          onChange={(event) => change("signature", event.target.value)} />
      </label>
      <Check checked={fields.use_html} onChange={(checked) => change("use_html", checked)}>
        Send as formatted HTML email (with plain-text fallback).
      </Check>
      <Check checked={fields.use_ai} onChange={(checked) => change("use_ai", checked)}>
        Use Gemini Free API to auto-write &amp; personalize each customer email.
      </Check>
      {fields.use_ai && <label className="grid gap-1 text-sm font-semibold">Gemini API Key (from Google AI Studio)
        <input type="password" className="input font-normal" value={fields.gemini_api_key}
          placeholder="AIza... (optional if GEMINI_API_KEY is set in environment)"
          onChange={(event) => change("gemini_api_key", event.target.value)} />
      </label>}
      <div className="grid gap-2">
        <span className="text-sm font-semibold">Contact source</span>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={"button " + (fields.source_mode === "file" ? "primary" : "secondary")}
            onClick={() => change("source_mode", "file")}>Upload CSV / Excel</button>
          <button type="button" className={"button " + (fields.source_mode === "sheet" ? "primary" : "secondary")}
            onClick={() => change("source_mode", "sheet")}>Google Sheet URL</button>
        </div>
      </div>
      {fields.source_mode === "sheet" ? <div className="grid gap-3">
        <label className="grid gap-1 text-sm font-semibold">Google Sheet URL
          <input required type="url" className="input font-normal" value={fields.sheet_url}
            placeholder="https://docs.google.com/spreadsheets/d/..."
            onChange={(event) => change("sheet_url", event.target.value)} />
        </label>
        <p className="-mt-2 text-xs text-muted">Set the Google Sheet Share access to &ldquo;Anyone with the link can view&rdquo;. New leads added to this sheet will import automatically while the server runs (or via Sync Sheet).</p>
        <Check checked={fields.auto_queue} onChange={(checked) => change("auto_queue", checked)}>
          Automatically queue newly added Google Sheet leads when this campaign is active.
        </Check>
      </div> : <label className="grid gap-1 text-sm font-semibold">Opt-in contact list
        <input required type="file" className="input font-normal" accept=".csv,.xlsx"
          onChange={(event) => setFile(event.target.files[0] ?? null)} />
      </label>}
      <Check checked={fields.permission_confirmed} onChange={(checked) => change("permission_confirmed", checked)}>
        These recipients agreed to receive this type of email. Rows need opt_in in consent and evidence in consent_source.
      </Check>
      <button type="submit" className="button primary justify-self-start"
        disabled={busy || (fields.source_mode === "file" ? !file : !fields.sheet_url.trim()) || !fields.permission_confirmed}>
        <FileText size={16} /> Prepare messages for review
      </button>
    </form>
  </section>;
}

function ReviewCampaign({ campaign, busy, run, reload, close, notify, cloud }) {
  const [current, setCurrent] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const [batchSize, setBatchSize] = useState("10");
  const [editing, setEditing] = useState(null);
  const [threadData, setThreadData] = useState(null);
  const [replyText, setReplyText] = useState("");
  const [filterSender, setFilterSender] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [filterReply, setFilterReply] = useState("");
  const sendersUsed = [...new Set(campaign.messages.map((item) => item.sender_email).filter(Boolean))];
  const filteredMessages = campaign.messages.filter((item) => {
    if (filterSender && item.sender_email !== filterSender) return false;
    if (filterStatus && item.status !== filterStatus) return false;
    if (filterReply === "none" && item.reply_status) return false;
    if (filterReply && filterReply !== "none" && item.reply_status !== filterReply) return false;
    return true;
  });
  const message = filteredMessages.find((item) => item.id === current) ?? filteredMessages[0] ?? null;
  const exportQuery = new URLSearchParams(
    Object.entries({ sender: filterSender, status: filterStatus, reply_status: filterReply }).filter(([, v]) => v)
  ).toString();
  const exportHref = `/api/outreach/campaign/${campaign.id}/export.csv${exportQuery ? `?${exportQuery}` : ""}`;
  const unqueued = campaign.messages.filter((item) => ["draft", "approved"].includes(item.status)).length;
  const queued = campaign.messages.filter((item) => ["queued", "sending"].includes(item.status)).length;
  const sent = campaign.messages.filter((item) => ["accepted", "found_in_sent"].includes(item.status)).length;
  const replied = campaign.messages.filter((item) => item.reply_status === "replied").length;
  const needsReview = (item) => item?.status === "uncertain" ||
    (item?.status === "sending" && Date.now() / 1000 - item.attempted_at > 120);
  const held = campaign.messages.some(needsReview);
  const canSend = ["draft", "approved"].includes(campaign.status) && campaign.verified
    && campaign.connected && !held && unqueued > 0;
  const canEdit = message && ["draft", "approved"].includes(message.status);
  const batchCount = Number(batchSize);
  const validBatch = Number.isInteger(batchCount) && batchCount >= 1 && batchCount <= unqueued;
  function queue(mode) {
    run("/queue", { id: campaign.id, mode, count: batchCount, message_id: message?.id,
      confirmed: confirm, request_id: crypto.randomUUID() }, async (result) => {
      setConfirm(false);
      reload(await jsonRequest("/campaign/" + campaign.id));
      notify(result.queued + " queued. Keep this local server running to send the messages.");
    });
  }
  return <section className="panel p-5">
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
      <button type="button" onClick={close} className="button secondary"><ArrowLeft size={15} /> Campaign list</button>
      <div className="flex flex-wrap gap-2">
        {campaign.sheet_source && <button type="button" className="button secondary" disabled={busy} onClick={() =>
          run("/sync-sheet", { id: campaign.id }, (result) => {
            reload(result.campaign);
            notify(result.added
              ? `Imported ${result.added} new lead${result.added === 1 ? "" : "s"} from Google Sheet.`
              : "Google Sheet checked: no new leads yet.");
          })
        }><RefreshCw size={15} /> Sync Google Sheet</button>}
        {sent > 0 && <button type="button" className="button secondary" disabled={busy} onClick={() =>
          run("/sync-replies", { id: campaign.id }, (result) => {
            reload(result.campaign);
            notify(`Checked ${result.checked} sent threads: ${result.replied} replies, ${result.unsubscribed} unsubscribes, ${result.bounced} bounces.`);
          })
        }>Sync replies & opt-outs</button>}
        <a className="button secondary" href={exportHref} download>Download CSV report</a>
      </div>
    </div>
    <h2 className="text-xl font-semibold break-words">{campaign.title}</h2>
    <p className="mt-1 text-sm text-muted"><strong>From</strong> {campaign.sender} · {campaign.messages.length} recipients</p>
    <p className="mt-2 text-sm font-medium text-muted">{unqueued} ready · {queued} in queue · {sent} sent{replied ? ` · ${replied} replied` : ""}</p>
    {campaign.notice && <p role="status" className="mt-3 rounded-lg bg-amber-100 p-3 text-sm text-amber-900">{campaign.notice}</p>}
    {campaign.status === "paused" ? <div className="mt-3 flex flex-wrap items-center gap-2">
      <span className="text-sm font-semibold text-muted">Queue paused</span>
      <button type="button" className="button secondary" disabled={busy || held} onClick={() =>
        run("/pause", { id: campaign.id, resume: true }, (result) => { reload(result); notify("Queue resumed."); })
      }>Resume sending</button>
    </div> : queued > 0 && <div className="mt-3 flex flex-wrap gap-2">
      <button type="button" className="button secondary" disabled={busy} onClick={() =>
        run("/pause", { id: campaign.id, resume: false }, (result) => { reload(result); notify("Queue paused. An already started send may finish."); })
      }>Pause sending</button>
      {cloud && <button type="button" className="button secondary" disabled={busy} onClick={() =>
        run("/tick", {}, async (result) => {
          reload(await jsonRequest("/campaign/" + campaign.id));
          notify(result.sent ? "Sent 1 queued message." : "Waiting for 60s sender pacing or daily limit.");
        })
      }>Process queue now</button>}
    </div>}
    <div className="mt-4 grid gap-2 sm:grid-cols-3">
      <label className="grid gap-1 text-xs font-semibold">Filter by sender email
        <select className="input font-normal" value={filterSender} onChange={(event) => setFilterSender(event.target.value)}>
          <option value="">All senders</option>
          {sendersUsed.map((email) => <option key={email} value={email}>{email}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-xs font-semibold">Filter by status
        <select className="input font-normal" value={filterStatus} onChange={(event) => setFilterStatus(event.target.value)}>
          <option value="">All statuses</option>
          {Object.entries(messageState).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-xs font-semibold">Filter by reply
        <select className="input font-normal" value={filterReply} onChange={(event) => setFilterReply(event.target.value)}>
          <option value="">All outcomes</option>
          <option value="replied">Replied</option>
          <option value="unsubscribed">Unsubscribed</option>
          <option value="bounced">Bounced</option>
          <option value="none">No reply yet</option>
        </select>
      </label>
    </div>
    <label className="mt-3 grid gap-1 text-sm font-semibold">Message preview ({filteredMessages.length} matching)
      <select className="input font-normal" value={message?.id ?? ""} onChange={(event) => {
        setCurrent(Number(event.target.value));
        setEditing(null);
        setThreadData(null);
        setReplyText("");
      }}>
        {filteredMessages.map((item) => <option key={item.id} value={item.id}>
          {item.email} · {messageState[item.status]}{item.sender_email ? ` · ${item.sender_email}` : ""}{item.reply_status ? ` · ${item.reply_status}` : ""}
        </option>)}
      </select>
    </label>
    {editing ? <form className="mt-3 grid gap-3 rounded-xl border border-line bg-canvas p-4" onSubmit={(event) => {
      event.preventDefault();
      run("/edit", { id: campaign.id, message_id: editing.id, subject: editing.subject, body: editing.body },
        (result) => { reload(result); setEditing(null); notify("Message updated."); });
    }}>
      <label className="grid gap-1 text-sm font-semibold">Subject
        <input required maxLength={200} className="input font-normal" value={editing.subject}
          onChange={(event) => setEditing({ ...editing, subject: event.target.value })} />
      </label>
      <label className="grid gap-1 text-sm font-semibold">Message body
        <textarea required rows={6} maxLength={5000} className="input resize-y font-normal" value={editing.body}
          onChange={(event) => setEditing({ ...editing, body: event.target.value })} />
      </label>
      <p className="text-xs text-muted">Your sender details and opt-out instructions stay attached.</p>
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className="button primary">Save message</button>
        <button type="button" className="button secondary" onClick={() => setEditing(null)}>Cancel edit</button>
      </div>
    </form> : message && <article className="mt-3 rounded-xl border border-line bg-canvas p-4 break-words">
      <h3 className="font-semibold">{message.subject}</h3>
      <p className="mt-1 text-sm text-muted">
        {messageState[message.status]}
        {message.reply_status ? ` · ${message.reply_status}` : ""}
        {message.sender_email ? ` · via ${message.sender_email}` : ""}
        {message.is_html ? " · HTML" : ""}
      </p>
      <p className="mt-3 text-sm whitespace-pre-wrap">{message.body}</p>
      <p className="mt-4 border-t border-line pt-3 text-xs text-muted">Consent source · {message.consent_evidence}</p>
      {canEdit && <button type="button" className="button secondary mt-3" onClick={() =>
        setEditing({ id: message.id, subject: message.subject, body: message.editable_body })
      }>Edit message</button>}
      {["accepted", "found_in_sent"].includes(message.status) && <button type="button" className="button secondary mt-3 ml-2" disabled={busy} onClick={async () => {
        try {
          setThreadData(await jsonRequest(`/campaign/${campaign.id}/thread/${message.id}`));
        } catch (error) {
          notify(error.message, true);
        }
      }}><Reply size={15} /> View thread &amp; reply</button>}
    </article>}
    {threadData && <div className="mt-4 grid gap-3 rounded-xl border border-line bg-canvas p-4">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Conversation with {threadData.recipient} (via {threadData.account_email})</h3>
        <button type="button" className="button secondary px-2.5 py-1 text-xs" onClick={() => setThreadData(null)}>Close</button>
      </div>
      <ul className="grid gap-2">
        {threadData.messages.map((item) => <li key={item.id} className="rounded-lg border border-line bg-white p-3 text-sm">
          <p className="text-xs font-semibold text-muted">{item.is_sent ? `Sent (${threadData.account_email})` : item.from} · {item.date}</p>
          <p className="mt-1 whitespace-pre-wrap">{item.snippet}</p>
        </li>)}
      </ul>
      <form className="grid gap-2" onSubmit={(event) => {
        event.preventDefault();
        const last = threadData.messages[threadData.messages.length - 1];
        run("/reply", {
          id: threadData.account_id,
          recipient: threadData.recipient,
          subject: threadData.subject,
          body: replyText,
          thread_id: threadData.thread_id,
          in_reply_to: last?.message_id || "",
        }, async () => {
          setReplyText("");
          setThreadData(await jsonRequest(`/campaign/${campaign.id}/thread/${message.id}`));
          notify("Reply sent from " + threadData.account_email + ".");
        });
      }}>
        <textarea required rows={3} maxLength={5000} className="input resize-y font-normal"
          placeholder="Write your reply..." value={replyText} onChange={(event) => setReplyText(event.target.value)} />
        <button type="submit" disabled={busy || !replyText.trim()} className="button primary justify-self-start">
          <Reply size={15} /> Send reply
        </button>
      </form>
    </div>}
    {campaign.status === "draft" && <button type="button" className="button primary mt-4" disabled={busy} onClick={() =>
      run("/approve", { id: campaign.id }, (result) => {
        reload(result);
        notify("Campaign approved. Review sender verification and opt-outs before sending.");
      })
    }>Approve all {campaign.messages.length} messages</button>}
    {unqueued > 0 && !campaign.verified &&
      <p className="mt-4 text-sm font-semibold text-muted">Verify this sender’s internal test reply in Gmail accounts before sending.</p>}
    {held && <div className="mt-4 grid gap-2">
      <p className="text-sm text-muted">Check Gmail Sent for the interrupted message. Select that message above to record what happened.</p>
      {needsReview(message) && <div className="flex flex-wrap gap-2">
        <button className="button secondary" type="button" disabled={busy} onClick={() => run("/reconcile",
          { id: campaign.id, message_id: message.id, accepted: true },
          (result) => { reload(result); notify("Recorded as found in Gmail Sent."); })}>Found in Gmail Sent</button>
        <button className="button secondary" type="button" disabled={busy} onClick={() => run("/reconcile",
          { id: campaign.id, message_id: message.id, accepted: false },
          (result) => { reload(result); notify("Message skipped."); })}>Skip this message</button>
      </div>}
    </div>}
    {canSend && !editing && <div className="mt-5 grid gap-3 border-t border-line pt-4">
      <h3 className="font-semibold">Send options</h3>
      <Check checked={confirm} onChange={setConfirm}>I authorize the selected sends to opted-in contacts and have recorded known opt-outs.</Check>
      <div className="flex flex-wrap items-end gap-2">
        <button type="button" className="button secondary" disabled={busy || !confirm || !canEdit}
          onClick={() => queue("one")}>Send this email</button>
        <label className="grid gap-1 text-xs font-semibold">Batch size
          <input className="input w-24" type="number" min="1" max={unqueued} value={batchSize}
            onChange={(event) => setBatchSize(event.target.value)} />
        </label>
        <button type="button" className="button secondary" disabled={busy || !confirm || !validBatch}
          onClick={() => queue("batch")}>Send batch</button>
        <button type="button" className="button primary" disabled={busy || !confirm}
          onClick={() => queue("all")}>Send all {unqueued}</button>
      </div>
      <p className="text-xs text-muted">Messages enter the queue and go out separately. This sender’s limit is {campaign.daily_limit} attempts per 24 hours, at least one minute apart.</p>
    </div>}
  </section>;
}

function LiveDashboard({ data, notify }) {
  const [live, setLive] = useState(null);
  const [search, setSearch] = useState("");
  const [campaignId, setCampaignId] = useState("");
  const [sender, setSender] = useState("");
  const [status, setStatus] = useState("");
  const [replyStatus, setReplyStatus] = useState("");

  async function loadDashboard() {
    try {
      setLive(await jsonRequest("/dashboard"));
    } catch (error) {
      notify(error.message, true);
    }
  }

  useEffect(() => {
    loadDashboard();
    const timer = setInterval(loadDashboard, 5000);
    return () => clearInterval(timer);
  }, []);

  const summary = live?.summary ?? { sent: 0, queued: 0, ready: 0, replied: 0, unsubscribed: 0, bounced: 0 };
  const rows = live?.messages ?? [];
  const keyword = search.trim().toLowerCase();
  const filtered = rows.filter((row) => {
    if (campaignId && String(row.campaign_id) !== campaignId) return false;
    if (sender && row.sender_email.toLowerCase() !== sender.toLowerCase()) return false;
    if (status && row.status !== status) return false;
    if (replyStatus === "none" && row.reply_status) return false;
    if (replyStatus && replyStatus !== "none" && row.reply_status !== replyStatus) return false;
    if (keyword && !`${row.email} ${row.subject} ${row.campaign_title} ${row.sender_email}`.toLowerCase().includes(keyword)) return false;
    return true;
  });
  const query = new URLSearchParams(
    Object.entries({ sender, campaign_id: campaignId, status, reply_status: replyStatus }).filter(([, v]) => v)
  ).toString();
  const csvHref = `/api/outreach/report.csv${query ? `?${query}` : ""}`;

  return <div className="grid gap-4">
    <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
      {[
        ["Sent", summary.sent, "bg-mint text-pine"],
        ["Queued / Sending", summary.queued, "bg-sky-100 text-sky-900"],
        ["Replied", summary.replied, "bg-emerald-100 text-emerald-900"],
        ["Unsub / Bounced", (summary.unsubscribed ?? 0) + (summary.bounced ?? 0), "bg-rose-100 text-rose-900"],
      ].map(([label, val, tone]) => <article key={label} className="panel p-4">
        <span className={"inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold " + tone}>{label}</span>
        <p className="mt-2 text-2xl font-semibold tabular-nums">{live ? val : "—"}</p>
      </article>)}
    </div>

    <section className="panel p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Email ID wise summary</h2>
        {sender && <button type="button" className="button secondary text-xs" onClick={() => setSender("")}>Show all senders</button>}
      </div>
      {(data.sender_report ?? []).length ? <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {(data.sender_report ?? []).map((acc) => <button key={acc.id} type="button"
          onClick={() => setSender(sender === acc.email ? "" : acc.email)}
          className={"rounded-xl border p-3 text-left transition " +
            (sender === acc.email ? "border-pine bg-mint/60" : "border-line bg-canvas hover:bg-mint/30")}>
          <p className="text-sm font-semibold break-all">{acc.email}</p>
          <p className="mt-1 text-xs text-muted">
            {acc.sent} sent · {acc.queued} queued · {acc.replied} replied · {acc.unsubscribed} unsub · {acc.bounced} bounced
          </p>
        </button>)}
      </div> : <p className="mt-2 text-sm text-muted">Connect a Gmail account to see sender stats.</p>}
    </section>

    <section className="panel p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">All live sends ({filtered.length})</h2>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="button secondary text-xs" onClick={loadDashboard}><RefreshCw size={14} /> Refresh</button>
          <a className="button primary text-xs" href={csvHref} download>Download filtered CSV</a>
        </div>
      </div>

      <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        <input type="search" className="input" placeholder="Search email or subject..." value={search}
          onChange={(event) => setSearch(event.target.value)} />
        <select className="input" value={campaignId} onChange={(event) => setCampaignId(event.target.value)}>
          <option value="">All campaigns</option>
          {(data.campaigns ?? []).map((c) => <option key={c.id} value={String(c.id)}>{c.title}</option>)}
        </select>
        <select className="input" value={sender} onChange={(event) => setSender(event.target.value)}>
          <option value="">All sender emails</option>
          {(data.sender_report ?? []).map((acc) => <option key={acc.id} value={acc.email}>{acc.email}</option>)}
        </select>
        <select className="input" value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="">All statuses</option>
          {Object.entries(messageState).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="input" value={replyStatus} onChange={(event) => setReplyStatus(event.target.value)}>
          <option value="">All reply outcomes</option>
          <option value="replied">Replied</option>
          <option value="unsubscribed">Unsubscribed</option>
          <option value="bounced">Bounced</option>
          <option value="none">No reply yet</option>
        </select>
      </div>

      {filtered.length ? <div className="mt-4 overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-line text-xs text-muted uppercase">
            <tr>
              <th className="py-2 pr-3">Recipient</th>
              <th className="py-2 pr-3">Campaign</th>
              <th className="py-2 pr-3">Sender Email</th>
              <th className="py-2 pr-3">Status</th>
              <th className="py-2">Outcome</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {filtered.map((row) => <tr key={row.id}>
              <td className="py-2.5 pr-3 font-medium break-all">{row.email}<span className="block text-xs font-normal text-muted">{row.subject}</span></td>
              <td className="py-2.5 pr-3 text-xs text-muted">{row.campaign_title}</td>
              <td className="py-2.5 pr-3 text-xs break-all">{row.sender_email || "—"}</td>
              <td className="py-2.5 pr-3 text-xs">{messageState[row.status] ?? row.status}</td>
              <td className="py-2.5 text-xs">{row.reply_status || "—"}</td>
            </tr>)}
          </tbody>
        </table>
      </div> : <p className="mt-4 text-sm text-muted">No messages match the selected filters.</p>}
    </section>
  </div>;
}


function InboxPanel({ accounts, busy, run, notify }) {
  const [inbox, setInbox] = useState(null);
  const [loading, setLoading] = useState(false);
  const [filterAccount, setFilterAccount] = useState("all");
  const [replying, setReplying] = useState(null);
  const [replyBody, setReplyBody] = useState("");

  async function loadInbox() {
    setLoading(true);
    try {
      setInbox(await jsonRequest("/inbox"));
    } catch (error) {
      notify(error.message, true);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { loadInbox(); }, []);

  const visible = (inbox?.messages ?? []).filter(
    (msg) => filterAccount === "all" || String(msg.account_id) === filterAccount
  );

  return <div className="grid gap-4">
    <div className="panel flex flex-wrap items-center justify-between gap-3 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Inbox size={18} className="text-pine" />
        <select className="input w-auto" value={filterAccount} onChange={(event) => setFilterAccount(event.target.value)}>
          <option value="all">All connected Gmail accounts ({accounts.length})</option>
          {accounts.map((acc) => <option key={acc.id} value={String(acc.id)}>{acc.email}</option>)}
        </select>
      </div>
      <button type="button" className="button secondary" disabled={loading || busy} onClick={loadInbox}>
        <RefreshCw size={15} /> {loading ? "Loading..." : "Refresh inbox"}
      </button>
    </div>
    {inbox?.errors?.length > 0 && <div className="rounded-lg bg-amber-100 p-3 text-sm text-amber-900">
      {inbox.errors.map((err) => <p key={err.account}>{err.account}: {err.error}</p>)}
    </div>}
    {!inbox ? <p className="panel p-5 text-sm text-muted">Loading emails across connected accounts…</p> :
      visible.length ? <div className="grid gap-3">
        {visible.map((msg) => <article key={`${msg.account_id}-${msg.id}`} className="panel p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="text-xs font-semibold text-pine">Inbox: {msg.account_email}</p>
              <h3 className="mt-1 font-semibold break-words">{msg.subject}</h3>
              <p className="text-xs text-muted break-all">From: {msg.from} · {msg.date}</p>
            </div>
            <button type="button" className="button secondary" onClick={() => {
              setReplying(replying?.id === msg.id ? null : msg);
              setReplyBody("");
            }}><Reply size={15} /> Reply</button>
          </div>
          <p className="mt-2 text-sm text-muted break-words">{msg.snippet}</p>
          {replying?.id === msg.id && <form className="mt-3 grid gap-2 border-t border-line pt-3" onSubmit={(event) => {
            event.preventDefault();
            run("/reply", {
              id: msg.account_id,
              recipient: msg.from,
              subject: msg.subject,
              body: replyBody,
              thread_id: msg.thread_id,
              in_reply_to: msg.message_id,
            }, () => {
              setReplying(null);
              setReplyBody("");
              notify("Reply sent from " + msg.account_email + ".");
            });
          }}>
            <textarea required rows={3} maxLength={5000} className="input resize-y font-normal"
              placeholder={`Reply to ${msg.from}...`} value={replyBody}
              onChange={(event) => setReplyBody(event.target.value)} />
            <div className="flex gap-2">
              <button type="submit" disabled={busy || !replyBody.trim()} className="button primary">
                <Reply size={15} /> Send reply
              </button>
              <button type="button" className="button secondary" onClick={() => setReplying(null)}>Cancel</button>
            </div>
          </form>}
        </article>)}
      </div> : <p className="panel p-5 text-sm text-muted">No inbox messages found for the selected account(s).</p>}
  </div>;
}


function SenderReport({ rows }) {
  const [selectedSender, setSelectedSender] = useState("");
  const visible = selectedSender ? rows.filter((row) => row.email === selectedSender) : rows;
  const csvUrl = "/api/outreach/report.csv" + (selectedSender ? `?sender=${encodeURIComponent(selectedSender)}` : "");
  return <section className="panel p-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-lg font-semibold">Email ID wise report</h2>
      <a className="button secondary text-xs" href={csvUrl} download>Download report CSV</a>
    </div>
    <label className="mt-3 grid gap-1 text-xs font-semibold">Filter by Gmail account
      <select className="input font-normal" value={selectedSender} onChange={(event) => setSelectedSender(event.target.value)}>
        <option value="">All Gmail accounts ({rows.length})</option>
        {rows.map((row) => <option key={row.id} value={row.email}>{row.email}</option>)}
      </select>
    </label>
    {visible.length ? <ul className="mt-3 divide-y divide-line text-sm">
      {visible.map((row) => <li key={row.id} className="py-2.5">
        <p className="font-semibold break-all">{row.email}</p>
        <p className="mt-0.5 text-xs text-muted">
          {row.sent} sent · {row.queued} queued · {row.replied} replied · {row.unsubscribed} unsub · {row.bounced} bounced · limit {row.daily_limit}/day
        </p>
      </li>)}
    </ul> : <p className="mt-2 text-sm text-muted">Connect a Gmail account to see sender stats.</p>}
  </section>;
}


function Suppression({ entries, busy, run, notify }) {
  const [email, setEmail] = useState("");
  return <section className="panel p-5">
    <h2 className="flex items-center gap-2 text-lg font-semibold"><UserMinus size={18} /> Suppression list</h2>
    <p className="mt-2 text-sm text-muted">Add addresses that opt out before the next send. They will be skipped across all campaigns.</p>
    <form className="mt-3 flex flex-wrap gap-2" onSubmit={(event) => {
      event.preventDefault();
      run("/suppress", { email }, (result) => { setEmail(""); notify(result.email + " suppressed."); });
    }}>
      <input type="email" className="input min-w-0 flex-1" aria-label="Email to suppress" required value={email}
        onChange={(event) => setEmail(event.target.value)} />
      <button type="submit" className="button secondary" disabled={busy}>Add opt-out</button>
    </form>
    {!!entries.length && <ul className="mt-3 divide-y divide-line text-sm text-muted">{entries.map((item) =>
      <li className="py-1.5 break-all" key={item}>{item}</li>)}</ul>}
  </section>;
}

export default function Outreach({ page, token, showAccounts, cloud = false }) {
  const [data, setData] = useState(null);
  const [campaign, setCampaign] = useState(null);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);

  async function refresh() {
    const current = await jsonRequest("");
    setData(current);
    return current;
  }

  const notify = (text, error = false) => setNotice({ text, error });
  useEffect(() => { refresh().catch((error) => notify(error.message, true)); }, []);
  const campaignId = campaign?.id;
  useEffect(() => {
    if (page !== "campaigns") return undefined;
    let active = true;
    const timer = setInterval(async () => {
      if (pending.current) return;
      try {
        const [latest, detail] = await Promise.all([
          jsonRequest(""), campaignId ? jsonRequest("/campaign/" + campaignId) : null,
        ]);
        if (active && !pending.current) {
          setData(latest);
          if (detail) setCampaign((current) => current?.id === campaignId ? detail : current);
        }
      } catch {
        // The last successful snapshot stays visible during a temporary interruption.
      }
    }, 4000);
    return () => { active = false; clearInterval(timer); };
  }, [page, campaignId]);

  useEffect(() => {
    if (!cloud || page !== "campaigns" || !token) return undefined;
    const hasQueued = data?.campaigns?.some((item) => item.queued > 0);
    if (!hasQueued) return undefined;
    const ticker = setInterval(async () => {
      if (pending.current) return;
      try {
        await jsonRequest("/tick", { method: "POST", body: "{}", headers: { "X-Sandbox-Token": token } });
        const [latest, detail] = await Promise.all([
          jsonRequest(""), campaignId ? jsonRequest("/campaign/" + campaignId) : null,
        ]);
        setData(latest);
        if (detail) setCampaign((current) => current?.id === campaignId ? detail : current);
      } catch {
        // Ignore transient background tick errors.
      }
    }, 15000);
    return () => clearInterval(ticker);
  }, [cloud, page, token, campaignId, data]);

  async function perform(action, options, next) {
    if (pending.current) return;
    if (!token) {
      notify("Dashboard is still loading. Try again in a moment.", true);
      return;
    }
    pending.current = true;
    setBusy(true);
    setNotice(null);
    try {
      const result = await jsonRequest(action, { method: "POST", ...options,
        headers: { ...options.headers, "X-Sandbox-Token": token } });
      await refresh();
      await next(result);
    } catch (error) {
      notify(error.message, true);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const run = (action, fields, next) => perform(action, { body: JSON.stringify(fields) }, next);
  const prepare = (fields, file) => (file
    ? perform("/prepare", { body: file, headers: {
        "X-Filename": encodeURIComponent(file.name),
        "X-Campaign-Form": encodeURIComponent(JSON.stringify(fields)),
      } }, async (result) => {
        setCampaign(await jsonRequest("/campaign/" + result.id));
        const skipped = result.invalid + Object.values(result.skipped).reduce((sum, count) => sum + count, 0);
        const aiNote = result.ai?.generated ? ` (${result.ai.generated} written by Gemini AI)` : "";
        notify(result.prepared + " personalized messages prepared" + aiNote + ". " + skipped + " rows skipped.");
      })
    : perform("/prepare-sheet", { body: JSON.stringify(fields) }, async (result) => {
        setCampaign(await jsonRequest("/campaign/" + result.id));
        const skipped = result.invalid + Object.values(result.skipped).reduce((sum, count) => sum + count, 0);
        const aiNote = result.ai?.generated ? ` (${result.ai.generated} written by Gemini AI)` : "";
        notify(result.prepared + " personalized messages prepared from Google Sheet" + aiNote + ". " + skipped + " rows skipped.");
      }));
  async function openCampaign(id) {
    setNotice(null);
    try {
      setCampaign(await jsonRequest("/campaign/" + id));
    } catch (error) {
      notify(error.message, true);
    }
  }

  if (!data) return <p role={notice?.error ? "alert" : "status"} className="panel p-5 text-sm">{notice?.text ?? "Loading Gmail workspace…"}</p>;
  const connected = data.accounts.filter((account) => account.connected);
  return <div className="grid gap-4">
    {notice && <div role={notice.error ? "alert" : "status"} className={"rounded-lg p-3 text-sm " +
      (notice.error ? "bg-rose-100 text-rose-900" : "bg-mint text-pine")}>{notice.text}</div>}
    {page === "dashboard" ? <LiveDashboard data={data} notify={notify} /> :
      page === "accounts" ? <Accounts data={data} busy={busy} run={run} setNotice={notify}
      setError={(message) => notify(message, true)} cloud={cloud} /> :
      page === "inbox" ? <InboxPanel accounts={connected} busy={busy} run={run} notify={notify} /> :
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        {campaign ? <ReviewCampaign key={campaign.id} campaign={campaign} busy={busy}
          run={run} reload={setCampaign} close={() => setCampaign(null)} notify={notify} cloud={cloud} /> :
          (connected.length ? <CampaignForm accounts={connected} limits={data.limits} busy={busy} prepare={prepare} /> :
            <section className="panel p-5">
              <h2 className="flex items-center gap-2 text-lg font-semibold"><Shield size={18} /> Connect a sender</h2>
              <p className="mt-2 text-sm text-muted">Choose one connected Gmail account per campaign.</p>
              <button type="button" className="button primary mt-4" onClick={showAccounts}>Open Gmail accounts</button>
            </section>)}
        <div className="grid gap-4">
          <section className="panel p-5">
            <h2 className="text-lg font-semibold">Campaigns</h2>
            {data.campaigns.length ? <ul className="mt-3 divide-y divide-line">
              {data.campaigns.map((item) => <li key={item.id}>
                <button type="button" className="w-full rounded-md px-2 py-2.5 text-left hover:bg-mint" onClick={() => openCampaign(item.id)}>
                  <span className="block text-sm font-semibold">{item.title}</span>
                  <span className="text-xs text-muted">{item.sender} · {item.accepted}/{item.recipients} sent · {item.queued} queued · {item.status}</span>
                </button>
              </li>)}
            </ul> : <p className="mt-2 text-sm text-muted">Prepared campaigns will appear here.</p>}
          </section>
          <SenderReport rows={data.sender_report ?? []} />
          <Suppression entries={data.suppressed} busy={busy} run={run} notify={notify} />
        </div>
      </div>}
  </div>;
}
