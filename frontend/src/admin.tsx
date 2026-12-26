import { useState, useEffect, useRef, type FormEvent } from "react";
import { api, clock, type Play } from "./api";
type Values = Record<string, any>;
type Run = (job: () => Promise<unknown>, message?: string) => Promise<void>;
type Panel = { run: Run; records: Values[]; refresh: () => Promise<void> };
function Fields({
  obj,
  change,
  labels,
}: {
  obj: Values;
  change: (v: Values) => void;
  labels: Record<string, string>;
}) {
  return (
    <div className="formgrid">
      {Object.entries(labels).map(([k, label]) => {
        const type = typeof obj[k];
        const update = (v: unknown) => change({ ...obj, [k]: v });
        return type === "boolean" ? (
          <label key={k}>
            <span>{label}</span>
            <input
              type="checkbox"
              checked={obj[k]}
              onChange={(e) => update(e.target.checked)}
            />
          </label>
        ) : (
          <label key={k}>
            {label}
            <input
              type={
                type === "number"
                  ? "number"
                  : ["installed", "purchased"].includes(k)
                    ? "date"
                    : "text"
              }
              step="any"
              value={obj[k] ?? ""}
              onChange={(e) =>
                update(
                  type === "number" ? Number(e.target.value) : e.target.value,
                )
              }
            />
          </label>
        );
      })}
    </div>
  );
}
function Scanner({ done }: { done: (s: string) => void }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [error, set] = useState("");
  useEffect(() => {
    let active = true,
      stop: () => void;
    import("@zxing/browser")
      .then(async ({ BrowserMultiFormatOneDReader }) => {
        if (!active) return;
        const controls =
          await new BrowserMultiFormatOneDReader().decodeFromConstraints(
            { video: { facingMode: { ideal: "environment" } } },
            ref.current!,
            (result) => {
              if (result && active) done(result.getText());
            },
          );
        stop = () => controls.stop();
        if (!active) stop();
      })
      .catch(() => set("Camera unavailable. Enter the barcode below."));
    return () => {
      active = false;
      stop?.();
    };
  }, []);
  return (
    <>
      {error && <p>{error}</p>}
      <video ref={ref} playsInline muted />
    </>
  );
}
const empty = {
  artist: "",
  album: "",
  date: "",
  year: 0,
  genre: "",
  label: "",
  catalog: "",
  country: "",
  color: "",
  rpm: 33,
  size: 12,
  art: "",
  purchased: "",
  condition: "",
  price: "",
  notes: "",
  cleaned: [],
  tracks: [],
  mbid: "",
};
function Library({ run, records, refresh }: Panel) {
  const [form, set] = useState<Values>({ ...empty }),
    [id, edit] = useState(0),
    [tracks, lines] = useState(""),
    [scan, camera] = useState(false),
    [q, query] = useState(""),
    [results, show] = useState<Values[]>([]),
    [warning, warn] = useState("");
  function select(a: Values) {
    edit(a.id || 0);
    const data = Object.fromEntries(
      Object.keys(empty).map((k) => [
        k,
        a[k] ?? empty[k as keyof typeof empty],
      ]),
    );
    set(data);
    lines(
      data.tracks
        .map(
          (t: Values) => t.side + " | " + t.title + " | " + clock(t.duration),
        )
        .join("\n"),
    );
    warn(
      a.uncertain
        ? "Side breaks were unavailable. Set sides from the sleeve before saving."
        : a.mbid
          ? "Verify RPM, size and side breaks against your pressing."
          : "",
    );
  }
  const lookup = (s: string) =>
    run(async () => {
      const found = await api("admin/search?q=" + encodeURIComponent(s));
      show(found);
      if (!found.length) throw Error("No matching releases");
    });
  const save = () =>
    run(async () => {
      if (![33, 45].includes(form.rpm) || ![7, 10, 12].includes(form.size))
        throw Error("Enter the speed and size shown on your pressing.");
      const items = tracks
        .trim()
        .split("\n")
        .map((line) => {
          const [side, title, stamp] = line.split("|").map((v) => v.trim());
          if (!side || !title || !stamp || !/^\d+(:[0-5]\d){0,2}$/.test(stamp))
            throw Error(
              "Use A | Title | 03:15 on each line. Enter 0 for an unknown time.",
            );
          return {
            side: side.toUpperCase(),
            title,
            duration: stamp.split(":").reduce((n, s) => n * 60 + Number(s), 0),
          };
        });
      await api("admin/records" + (id ? "/" + id : ""), id ? "PUT" : "POST", {
        ...form,
        tracks: items,
      });
      select(empty);
      await refresh();
    }, "Record saved");
  return (
    <>
      <h2>Pressings</h2>
      <div className="row">
        <select
          aria-label="Edit pressing"
          value={id}
          onChange={(e) =>
            select(records.find((a) => a.id === +e.target.value) || empty)
          }
        >
          <option value="0">New pressing</option>
          {records.map((a) => (
            <option key={a.id} value={a.id}>
              {a.artist} · {a.album} · {a.catalog}
            </option>
          ))}
        </select>
        <button className="btn" onClick={() => select(empty)}>
          Clear
        </button>
      </div>
      {!id && (
        <>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              lookup(q);
            }}
          >
            <input
              placeholder="Album, artist or barcode"
              value={q}
              onChange={(e) => query(e.target.value)}
            />
            <button className="btn">Search MusicBrainz</button>
            <button type="button" className="btn" onClick={() => camera(!scan)}>
              {scan ? "Close camera" : "Scan barcode"}
            </button>
          </form>
          {scan && (
            <Scanner
              done={(s) => {
                query(s);
                camera(false);
                lookup(s);
              }}
            />
          )}
          {results.map((r) => (
            <p key={r.id}>
              <button
                onClick={() =>
                  run(async () => {
                    select(await api("admin/release/" + r.id));
                    show([]);
                  })
                }
              >
                {[r.artist, r.title, r.date, r.format, r.country, r.catalog]
                  .filter(Boolean)
                  .join(" · ")}
              </button>
            </p>
          ))}
        </>
      )}
      {warning && <p>{warning}</p>}
      <Fields
        obj={form}
        change={set}
        labels={{
          artist: "Artist",
          album: "Album",
          year: "Release year",
          date: "Release date",
          genre: "Genre",
          label: "Label",
          country: "Country",
          catalog: "Catalog number",
          color: "Vinyl color",
          size: "Size in inches (7, 10 or 12)",
          rpm: "Speed (33 or 45)",
        }}
      />
      <label className="stack">
        Tracks · Side | Title | MM:SS
        <textarea
          rows={8}
          placeholder="A | Track name | 03:15"
          value={tracks}
          onChange={(e) => lines(e.target.value)}
        />
      </label>
      <div className="row">
        {form.art && <img src={form.art} width="96" alt="Cover" />}
        <label>
          Public artwork
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f)
                run(async () => {
                  const b = new FormData();
                  b.append("file", f);
                  set({ ...form, ...(await api("admin/art", "POST", b)) });
                });
            }}
          />
        </label>
        <button onClick={() => set({ ...form, art: "" })}>Clear artwork</button>
      </div>
      <h3>Private details</h3>
      <Fields
        obj={form}
        change={set}
        labels={{
          purchased: "Purchased",
          price: "Price and currency",
          condition: "Condition",
          notes: "Notes",
        }}
      />
      <div className="row">
        <label>
          Log cleaning
          <input
            type="date"
            onChange={(e) => {
              if (e.target.value)
                set({
                  ...form,
                  cleaned: [
                    ...new Set([...form.cleaned, e.target.value]),
                  ].sort(),
                });
            }}
          />
        </label>
        {form.cleaned.map((x: string) => (
          <button
            key={x}
            onClick={() =>
              set({
                ...form,
                cleaned: form.cleaned.filter((v: string) => v !== x),
              })
            }
          >
            {x} ×
          </button>
        ))}
      </div>
      <button className="btn primary" onClick={save}>
        Save record
      </button>
    </>
  );
}
function Device({
  run,
  records,
  status,
}: {
  run: Run;
  records: Values[];
  status: Values;
}) {
  const [c, set] = useState(status.config);
  const d = status.device;
  const fingerprints = d.provider === "shazamio";
  return (
    <>
      <div className="row">
        <h2>Raspberry Pi · {status.state}</h2>
        <code>
          {status.last_seen
            ? "Last update " +
              new Date(status.last_seen * 1000).toLocaleString()
            : "No heartbeat yet"}
        </code>
      </div>
      <p>
        CPU {d.cpu}% · Memory {d.ram}% · Disk {d.disk}% · {d.temp ?? "—"} °C
      </p>
      <label>
        Input level <meter min={0} max={1} value={d.level} />{" "}
        {d.mic
          ? d.level >= 1
            ? "≥ -10 dBFS"
            : d.level <= 0
              ? "≤ -70 dBFS"
              : `≈ ${Math.round(d.level * 60 - 70)} dBFS`
          : "Closed"}
      </label>
      <p>
        {fingerprints
          ? "ShazamIO · Fingerprints only"
          : `AudD key ${d.key ? "present" : "missing"} · Estimated cost ${(d.calls * c.unit_cost).toFixed(2)} USD`}
        {" · "}
        {d.calls} requests this month
      </p>
      <p>
        MusicBrainz {status.musicbrainz ? "configured" : "contact missing"} ·
        Last.fm {status.lastfm ? "configured" : "credentials missing"}
      </p>
      <h3>Capture and privacy</h3>
      <p>
        Enable the microphone alone to check its level.{" "}
        {fingerprints
          ? "Recognition sends locally computed fingerprints to Shazam. Audio stays on the Pi."
          : "Recognition sends short samples to AudD and may capture speech."}{" "}
        Settings reach the Pi on its next check-in. Use the hardware mute switch
        for immediate privacy.
      </p>
      <Fields
        obj={c}
        change={set}
        labels={{
          mic: "Enable microphone",
          recognize: fingerprints
            ? "Allow Shazam fingerprints"
            : "Allow AudD sample uploads",
          public: "Publish live status and new plays",
          visual: "Share aggregated meters while playing",
          mono: "Monochrome artwork",
          scrobble: "Scrobble public plays to Last.fm",
        }}
      />
      <div className="row">
        <label>
          Microphone
          <select
            value={c.device}
            onChange={(e) => set({ ...c, device: e.target.value })}
          >
            <option value="">Auto · USB or default</option>
            {d.devices.map((m: string) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </label>
        <label>
          Preferred pressing
          <select
            value={c.preferred || 0}
            onChange={(e) => set({ ...c, preferred: +e.target.value || null })}
          >
            <option value={0}>Automatic</option>
            {records.map((a) => (
              <option key={a.id} value={a.id}>
                {a.album} · {a.catalog}
              </option>
            ))}
          </select>
        </label>
      </div>
      <Fields
        obj={c}
        change={set}
        labels={{
          threshold: "Input threshold (−75 to −10 dBFS)",
          interval: "Recheck seconds (45–900)",
          budget: "Monthly request limit",
          ...(fingerprints ? {} : { unit_cost: "Estimated USD per request" }),
        }}
      />
      <h3>Strict speaker recognition</h3>
      <label>
        <input
          type="checkbox"
          checked={c.strict_threshold != null}
          onChange={(e) =>
            set({
              ...c,
              strict_threshold: e.target.checked
                ? (c.loud_threshold ?? -25)
                : null,
            })
          }
        />
        Ignore music below the speaker level
      </label>
      {c.strict_threshold != null && (
        <label>
          Speaker threshold (-60 to -3 dBFS)
          <input
            type="number"
            min={-60}
            max={-3}
            step={1}
            value={c.strict_threshold}
            onChange={(e) =>
              set({ ...c, strict_threshold: Number(e.target.value) })
            }
          />
        </label>
      )}
      <p>
        Use the input meter above to compare phone music and vinyl at their
        usual volumes. Set this threshold above the phone and below the record.
        At least 75% of a recognition sample must exceed the effective threshold
        (the higher of this and the normal input threshold). Short quiet
        passages retain the existing match; sustained quiet stops playback
        detection after about four seconds. Volume alone cannot identify the
        physical source.
      </p>
      {fingerprints && (
        <>
          <h3>Speaker-side recognition</h3>
          <label>
            <input
              type="checkbox"
              checked={c.loud_threshold != null}
              onChange={(e) =>
                set({ ...c, loud_threshold: e.target.checked ? -25 : null })
              }
            />
            Force recognition above a calibrated input level
          </label>
          {c.loud_threshold != null && (
            <label>
              Loud-input threshold (−60 to −3 dBFS)
              <input
                type="number"
                min={-60}
                max={-3}
                step={1}
                value={c.loud_threshold}
                onChange={(e) =>
                  set({ ...c, loud_threshold: Number(e.target.value) })
                }
              />
            </label>
          )}
          <p>
            Set the threshold above the level of normal conversation, but below
            the level of playing music. The normal input threshold still
            applies, including the strict speaker threshold when enabled.
            Sustained loud sound can trigger a Shazam fingerprint even without a
            tonal match; loud voices and other noises may also trigger a
            request. Raw audio remains on the Pi.
          </p>
        </>
      )}
      <h3>Available visitor alerts</h3>
      <div className="row">
        {["5", "1", "end", "runout"].map((x) => (
          <label key={x}>
            <input
              type="checkbox"
              checked={c.alerts.includes(x)}
              onChange={(e) =>
                set({
                  ...c,
                  alerts: e.target.checked
                    ? [...c.alerts, x]
                    : c.alerts.filter((a: string) => a !== x),
                })
              }
            />
            {isNaN(+x) ? x : x + " min"}
          </label>
        ))}
      </div>
      <button
        className="btn primary"
        onClick={() =>
          run(
            () => api("admin/config", "PUT", c),
            "Settings saved. Check the Pi heartbeat to confirm receipt.",
          )
        }
      >
        Save settings
      </button>
      <h3>Recognition log</h3>
      {status.log.map((a: Values, i: number) => (
        <p key={i}>
          <code>
            {new Date(a.time * 1000).toLocaleString()} · {a.result} {a.track}
          </code>
        </p>
      ))}
    </>
  );
}
function Care({ run, records }: Panel) {
  const [data, set] = useState<Values>();
  const load = async () => set(await api("admin/maintenance"));
  useEffect(() => {
    run(load);
  }, []);
  if (!data) return null;
  const { styli, cleaning_days, usage } = data;
  return (
    <>
      <h2>Stylus history</h2>
      <p>
        Estimates use logged listening time. Enter an offset in hours to correct
        for prior use or missed plays.
      </p>
      {styli.map((s: Values, i: number) => (
        <div key={i}>
          <Fields
            obj={s}
            change={(v) =>
              set({
                ...data,
                styli: styli.map((a: Values, j: number) => (i === j ? v : a)),
              })
            }
            labels={{
              name: "Stylus",
              installed: "Installed",
              lifetime: "Recommended lifetime (h)",
              offset: "Manual offset (h)",
            }}
          />
          {usage[i] && (
            <p>
              {usage[i].hours} h used · {usage[i].daily} h per day ·{" "}
              {usage[i].remaining} h remaining{" "}
              {i === styli.length - 1 && usage[i].remaining < 50
                ? "· Replacement due soon"
                : ""}
            </p>
          )}
        </div>
      ))}
      <button
        className="btn"
        onClick={() =>
          set({
            ...data,
            styli: [
              ...styli,
              { name: "", installed: "", lifetime: 1000, offset: 0 },
            ],
          })
        }
      >
        Add stylus
      </button>
      <h3>Cleaning reminders</h3>
      <label>
        Interval in days
        <input
          type="number"
          value={cleaning_days}
          onChange={(e) => set({ ...data, cleaning_days: +e.target.value })}
        />
      </label>
      {records.map((a) => (
        <p key={a.id}>
          {a.album} · {a.cleaned.join(", ") || "No cleaning logged"}{" "}
          {Date.now() - Date.parse(a.cleaned.at(-1)) > cleaning_days * 86400000
            ? "· Cleaning due"
            : ""}
        </p>
      ))}
      <button
        className="btn primary"
        onClick={() =>
          run(async () => {
            await api("admin/maintenance", "PUT", { styli, cleaning_days });
            await load();
          }, "Maintenance saved")
        }
      >
        Save maintenance
      </button>
    </>
  );
}
function Corrections({ run, records }: Panel) {
  const [items, set] = useState<Play[]>([]),
    [offset, page] = useState(0),
    [edit, select] = useState<Values>();
  const load = async () => set(await api("admin/history?offset=" + offset));
  useEffect(() => {
    run(load);
  }, [offset]);
  return (
    <>
      <h2>Correct history</h2>
      {edit && (
        <>
          <Fields
            obj={edit}
            change={select}
            labels={{
              title: "Title",
              artist: "Artist",
              album: "Album",
              side: "Side",
              seconds: "Listening seconds",
              hidden: "Hide from visitors",
            }}
          />
          <div className="row">
            <select
              value={edit.record_id || 0}
              onChange={(e) =>
                select({ ...edit, record_id: +e.target.value || null })
              }
            >
              <option value="0">No pressing</option>
              {records.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.album} · {a.catalog}
                </option>
              ))}
            </select>
            <button
              className="btn"
              onClick={() =>
                run(async () => {
                  const {
                    title,
                    album,
                    artist,
                    side,
                    seconds,
                    record_id,
                    hidden,
                  } = edit;
                  await api("admin/history/" + edit.id, "PUT", {
                    title,
                    album,
                    artist,
                    side,
                    seconds,
                    record_id,
                    hidden,
                  });
                  select(undefined);
                  await load();
                }, "Play corrected")
              }
            >
              Save correction
            </button>
          </div>
        </>
      )}
      {items.map((p) => (
        <p key={p.id}>
          <button
            onClick={() => {
              select(p);
              window.scrollTo(0, 0);
            }}
          >
            {new Date(p.started * 1000).toLocaleString()} · {p.artist} ·{" "}
            {p.title} · {p.confidence}
          </button>
        </p>
      ))}
      <div className="row">
        <button disabled={!offset} onClick={() => page(offset - 50)}>
          Newer
        </button>
        <button disabled={items.length < 50} onClick={() => page(offset + 50)}>
          Older
        </button>
      </div>
    </>
  );
}
function CollectionManager({ run }: { run: Run }) {
  const [entries, setEntries] = useState<Values[]>([]);
  const refresh = async () => setEntries(await api("admin/collection"));
  useEffect(() => {
    void run(refresh);
  }, []);
  return (
    <>
      <h2>Collection</h2>
      <p className="dim">
        Albums appear publicly after all tracks have been recognized. Remove or
        restore entries without deleting listening history.
      </p>
      {!entries.length && <p>No collection entries.</p>}
      {entries.map((a) => (
        <div className="row" key={a.id}>
          <span>
            {a.artist} — {a.album}
            {a.hidden ? " (removed)" : ""}
            {a.total_tracks
              ? ` · ${a.heard_tracks}/${a.total_tracks} tracks`
              : ` · ${a.heard_tracks} tracks, tracklist pending`}
          </span>
          <button
            className="btn"
            aria-label={`${a.hidden ? "Restore" : "Remove"} ${a.album}`}
            onClick={() =>
              run(
                async () => {
                  await api("admin/collection/" + a.id, "PUT", {
                    hidden: !a.hidden,
                  });
                  await refresh();
                },
                a.hidden ? "Album restored" : "Album removed from collection",
              )
            }
          >
            {a.hidden ? "Restore" : "Remove"}
          </button>
        </div>
      ))}
    </>
  );
}
export default function Admin() {
  const [tab, pick] = useState("Device"),
    [status, set] = useState<Values>(),
    [records, library] = useState<Values[]>([]),
    [message, notify] = useState("");
  const refresh = async () => library(await api("admin/records"));
  const poll = async () => set(await api("admin/status"));
  const run: Run = async (job, msg = "") => {
    notify("");
    try {
      await job();
      notify(msg);
    } catch (e) {
      notify((e as Error).message);
    }
  };
  useEffect(() => {
    poll().catch(() => {});
  }, []);
  const signed = !!status;
  useEffect(() => {
    if (!signed) return;
    run(refresh);
    const id = setInterval(() => poll().catch(() => set(undefined)), 5000);
    return () => clearInterval(id);
  }, [signed]);
  const login = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const password = new FormData(e.currentTarget).get("password");
    run(async () => {
      await api("admin/login", "POST", { password });
      await poll();
    });
  };
  const panel = { run, records, refresh };
  return (
    <section>
      <h1>Owner</h1>
      {message && (
        <p className="notice" role="status">
          {message}
        </p>
      )}
      {!status ? (
        <form className="panel" onSubmit={login}>
          <div className="row">
            <label>
              Password
              <input
                type="password"
                name="password"
                autoComplete="current-password"
                required
              />
            </label>
            <button className="btn primary">Sign in</button>
          </div>
        </form>
      ) : (
        <div className="panel">
          <div className="row">
            {["Device", "Records", "Collection", "History", "Maintenance"].map(
              (t) => (
                <button
                  className="btn"
                  aria-pressed={t === tab}
                  key={t}
                  onClick={() => {
                    pick(t);
                    notify("");
                  }}
                >
                  {t}
                </button>
              ),
            )}
            <a className="btn" href="/api/admin/backup">
              Download backup
            </a>
            <button
              onClick={() =>
                run(async () => {
                  await api("admin/logout", "POST");
                  set(undefined);
                  library([]);
                })
              }
            >
              Sign out
            </button>
          </div>
          <div className="panel">
            {tab === "Device" ? (
              <Device {...panel} status={status} />
            ) : tab === "Records" ? (
              <Library {...panel} />
            ) : tab === "Collection" ? (
              <CollectionManager run={run} />
            ) : tab === "Maintenance" ? (
              <Care {...panel} />
            ) : (
              <Corrections {...panel} />
            )}
          </div>
        </div>
      )}
    </section>
  );
}
