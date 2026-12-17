"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  Plane,
  Home,
  Plus,
  Trash2,
  Pencil,
  Send,
  X,
  Check,
} from "lucide-react";

type Trip = {
  id: number;
  name: string;
  start_date: string;
  end_date: string;
  budget: number | null;
  is_active: boolean;
  is_past: boolean;
};

type TripSummary = Trip & {
  expenses_total: number;
  income_total: number;
  remaining: number | null;
  used_percent: number | null;
  total_days: number;
  current_day: number;
  categories: { category: string; amount: number }[];
  transactions_count: number;
};

type TripTransaction = {
  id: number;
  date: string;
  description: string;
  amount: number;
  category: string;
  type: string;
};

type EnvResponse = {
  env: "main" | "trip";
  active_trip: TripSummary | null;
};

type TripForm = {
  name: string;
  start_date: string;
  end_date: string;
  budget: string;
};

const emptyForm: TripForm = { name: "", start_date: "", end_date: "", budget: "" };

function formatCurrency(value: number) {
  return `₪${(Math.round(value * 100) / 100).toLocaleString("he-IL")}`;
}

function formatDate(iso: string) {
  const [y, m, d] = iso.split("-").map(Number);
  return `${d}/${m}/${y}`;
}

export default function EventsPage() {
  const backendUrl =
    process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

  const [authChecked, setAuthChecked] = useState(false);
  const [trips, setTrips] = useState<TripSummary[]>([]);
  const [env, setEnv] = useState<EnvResponse | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [tripsLoaded, setTripsLoaded] = useState(false);
  const [summary, setSummary] = useState<TripSummary | null>(null);
  const [transactions, setTransactions] = useState<TripTransaction[]>([]);

  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<TripForm>(emptyForm);
  const [formError, setFormError] = useState<string | null>(null);

  const [quickText, setQuickText] = useState("");
  const [quickSending, setQuickSending] = useState(false);
  const [quickResult, setQuickResult] = useState<{ ok: boolean; message: string } | null>(null);

  function getAccessToken() {
    if (typeof window === "undefined") return null;
    return localStorage.getItem("access_token");
  }

  async function fetchWithAuth(url: string, init?: RequestInit) {
    const token = getAccessToken();
    const res = await fetch(url, {
      ...init,
      headers: {
        ...(init?.headers ?? {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });

    if (res.status === 401) {
      localStorage.removeItem("access_token");
      window.location.href = "/auth";
      throw new Error("Unauthorized");
    }

    return res;
  }

  async function checkAuth() {
    try {
      if (!getAccessToken()) {
        window.location.href = "/auth";
        return;
      }
      const res = await fetchWithAuth(`${backendUrl}/api/me`);
      if (!res.ok) {
        localStorage.removeItem("access_token");
        window.location.href = "/auth";
        return;
      }
      setAuthChecked(true);
    } catch (error) {
      console.error("checkAuth error:", error);
    }
  }

  async function loadTrips() {
    try {
      const [tripsRes, envRes] = await Promise.all([
        fetchWithAuth(`${backendUrl}/api/trips`),
        fetchWithAuth(`${backendUrl}/api/trips/env`),
      ]);
      const tripsData: TripSummary[] = tripsRes.ok ? await tripsRes.json() : [];
      const envData: EnvResponse | null = envRes.ok ? await envRes.json() : null;

      setTrips(Array.isArray(tripsData) ? tripsData : []);
      setEnv(envData);
    } catch (error) {
      console.error("loadTrips error:", error);
    } finally {
      setTripsLoaded(true);
    }
  }

  function readIdFromUrl(): number | null {
    if (typeof window === "undefined") return null;
    const id = Number(new URLSearchParams(window.location.search).get("id"));
    return Number.isFinite(id) && id > 0 ? id : null;
  }

  function openTrip(id: number) {
    window.history.pushState({}, "", `/events?id=${id}`);
    setQuickResult(null);
    setSelectedId(id);
    window.scrollTo(0, 0);
  }

  function backToList() {
    window.history.pushState({}, "", "/events");
    setSelectedId(null);
    setSummary(null);
    setTransactions([]);
    loadTrips();
  }

  async function loadTrip(tripId: number) {
    try {
      const res = await fetchWithAuth(`${backendUrl}/api/trips/${tripId}`);
      if (!res.ok) {
        setSummary(null);
        setTransactions([]);
        return;
      }
      const data = await res.json();
      setSummary(data.summary);
      setTransactions(Array.isArray(data.transactions) ? data.transactions : []);
    } catch (error) {
      console.error("loadTrip error:", error);
    }
  }

  async function switchEnv(target: "main" | "trip") {
    try {
      const res = await fetchWithAuth(`${backendUrl}/api/trips/env`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ env: target }),
      });
      if (res.ok) setEnv(await res.json());
    } catch (error) {
      console.error("switchEnv error:", error);
    }
  }

  function openCreate() {
    const today = new Date();
    const iso = (d: Date) =>
      `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const end = new Date(today);
    end.setDate(end.getDate() + 5);
    setForm({ name: "", start_date: iso(today), end_date: iso(end), budget: "" });
    setEditingId(null);
    setFormError(null);
    setFormOpen(true);
  }

  function openEdit(trip: Trip) {
    setForm({
      name: trip.name,
      start_date: trip.start_date,
      end_date: trip.end_date,
      budget: trip.budget ? String(trip.budget) : "",
    });
    setEditingId(trip.id);
    setFormError(null);
    setFormOpen(true);
  }

  async function saveTrip() {
    if (!form.name.trim() || !form.start_date || !form.end_date) {
      setFormError("צריך שם, תאריך התחלה ותאריך סיום.");
      return;
    }
    if (form.end_date < form.start_date) {
      setFormError("תאריך הסיום לפני תאריך ההתחלה.");
      return;
    }

    const body = JSON.stringify({
      name: form.name.trim(),
      start_date: form.start_date,
      end_date: form.end_date,
      budget: form.budget ? Number(form.budget) : null,
    });

    try {
      const res = await fetchWithAuth(
        editingId ? `${backendUrl}/api/trips/${editingId}` : `${backendUrl}/api/trips`,
        {
          method: editingId ? "PUT" : "POST",
          headers: { "Content-Type": "application/json" },
          body,
        }
      );
      if (!res.ok) {
        setFormError("השמירה נכשלה, נסה שוב.");
        return;
      }
      const saved: Trip = await res.json();
      setFormOpen(false);
      await loadTrips();
      if (saved.id === selectedId) {
        loadTrip(saved.id);
      } else {
        openTrip(saved.id);
      }
    } catch (error) {
      console.error("saveTrip error:", error);
      setFormError("השמירה נכשלה, נסה שוב.");
    }
  }

  async function removeTrip(trip: Trip) {
    if (!window.confirm(`למחוק את האירוע '${trip.name}'? הרשומות שלו יעברו לסביבה הראשית.`)) {
      return;
    }
    try {
      const res = await fetchWithAuth(`${backendUrl}/api/trips/${trip.id}`, { method: "DELETE" });
      if (res.ok) backToList();
    } catch (error) {
      console.error("removeTrip error:", error);
    }
  }

  async function deleteTransaction(id: number) {
    try {
      const res = await fetchWithAuth(`${backendUrl}/api/transactions/${id}`, { method: "DELETE" });
      if (res.ok && selectedId) loadTrip(selectedId);
    } catch (error) {
      console.error("deleteTransaction error:", error);
    }
  }

  async function sendQuickText(e: React.FormEvent) {
    e.preventDefault();
    const text = quickText.trim();
    if (!text || quickSending || !selectedId) return;

    setQuickSending(true);
    setQuickResult(null);
    try {
      const res = await fetchWithAuth(
        `${backendUrl}/api/trips/${selectedId}/transactions/from-text`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text }),
        }
      );
      if (!res.ok) {
        setQuickResult({ ok: false, message: "משהו השתבש, נסה שוב." });
        return;
      }
      const data: { success: boolean; message: string } = await res.json();
      setQuickResult({ ok: data.success, message: data.message });
      if (data.success) {
        setQuickText("");
        loadTrip(selectedId);
      }
    } catch (error) {
      console.error("sendQuickText error:", error);
      setQuickResult({ ok: false, message: "משהו השתבש, נסה שוב." });
    } finally {
      setQuickSending(false);
    }
  }

  useEffect(() => {
    checkAuth();
    setSelectedId(readIdFromUrl());
    const onPopState = () => setSelectedId(readIdFromUrl());
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (authChecked) loadTrips();
  }, [authChecked]);

  useEffect(() => {
    if (authChecked && selectedId) loadTrip(selectedId);
  }, [selectedId, authChecked]);

  const selectedTrip = useMemo(
    () => trips.find((t) => t.id === selectedId) ?? null,
    [trips, selectedId]
  );

  const groupedTrips = useMemo(() => {
    const active = trips.filter((t) => t.is_active);
    const upcoming = trips
      .filter((t) => !t.is_active && !t.is_past)
      .sort((a, b) => a.start_date.localeCompare(b.start_date));
    const past = trips.filter((t) => t.is_past);
    return [
      { title: "עכשיו", items: active },
      { title: "בקרוב", items: upcoming },
      { title: "עברו", items: past },
    ].filter((g) => g.items.length > 0);
  }, [trips]);

  const usedPercent = summary?.used_percent ?? 0;
  const overBudget = summary?.remaining !== null && summary?.remaining !== undefined && summary.remaining < 0;

  if (!authChecked) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-gradient-to-b from-sky-50 via-cyan-50 to-emerald-50 text-slate-900">
        <div className="text-lg font-medium">טוען...</div>
      </main>
    );
  }

  return (
    <main dir="rtl" className="min-h-screen bg-gradient-to-b from-sky-50 via-cyan-50 to-emerald-50 text-slate-900">
      <div className="mx-auto max-w-md space-y-4 p-4">
        <div className="flex items-center justify-between">
          {selectedId ? (
            <button onClick={backToList} className="flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
              <ArrowRight size={16} />
              כל האירועים
            </button>
          ) : (
            <Link href="/" className="flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
              <ArrowRight size={16} />
              לדף הבית
            </Link>
          )}
          <h1 className="text-2xl font-bold text-sky-700">✈️ אירועים</h1>
          <button
            onClick={openCreate}
            className="flex items-center gap-1 rounded-full bg-sky-600 px-3 py-1.5 text-sm font-semibold text-white shadow hover:bg-sky-700"
          >
            <Plus size={16} />
            אירוע חדש
          </button>
        </div>

        {env?.active_trip && (!selectedId || selectedId === env.active_trip.id) && (
          <div className="rounded-[2rem] border border-sky-100 bg-white p-4 shadow-sm">
            <div className="text-sm text-slate-500">רשומות חדשות (בבוט) נרשמות עכשיו ל:</div>
            <div className="mt-1 text-lg font-bold">
              {env.env === "trip" ? `✈️ ${env.active_trip.name}` : "🏠 הסביבה הראשית"}
            </div>
            <button
              onClick={() => switchEnv(env.env === "trip" ? "main" : "trip")}
              className="mt-3 flex w-full items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-slate-50 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-100"
            >
              {env.env === "trip" ? (
                <>
                  <Home size={16} /> מעבר לסביבה הראשית
                </>
              ) : (
                <>
                  <Plane size={16} /> חזרה לסביבת הטיול
                </>
              )}
            </button>
          </div>
        )}

        {!selectedId && tripsLoaded && trips.length === 0 && (
          <div className="rounded-[2rem] bg-white p-6 text-center shadow-sm">
            <div className="text-4xl">🧳</div>
            <div className="mt-2 font-semibold">עוד אין אירועים</div>
            <div className="mt-1 text-sm text-slate-500">
              פותחים טיול עם תאריכים ותקציב, ובתאריכים האלה כל הוצאה שתשלח לבוט נכנסת אליו.
            </div>
          </div>
        )}

        {!selectedId &&
          groupedTrips.map((group) => (
            <div key={group.title} className="space-y-2">
              <div className="px-1 text-sm font-semibold text-slate-500">{group.title}</div>
              {group.items.map((t) => {
                const percent = t.budget ? Math.min((t.expenses_total / t.budget) * 100, 100) : 0;
                const over = t.remaining !== null && t.remaining < 0;
                return (
                  <button
                    key={t.id}
                    onClick={() => openTrip(t.id)}
                    className="block w-full rounded-[1.6rem] bg-white p-4 text-right shadow-sm transition hover:shadow-md"
                  >
                    <div className="flex items-center justify-between">
                      <div className="text-lg font-bold">
                        {t.is_active ? "🟢 " : ""}
                        {t.name}
                      </div>
                      <div className="text-lg font-bold text-rose-500">{formatCurrency(t.expenses_total)}</div>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-xs text-slate-500">
                      <span>
                        {formatDate(t.start_date)} – {formatDate(t.end_date)} · {t.total_days === 1 ? "יום אחד" : `${t.total_days} ימים`}
                      </span>
                      <span>{t.budget ? `מתוך ${formatCurrency(t.budget)}` : `${t.transactions_count} רשומות`}</span>
                    </div>
                    {t.budget ? (
                      <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                        <div
                          className={`h-full rounded-full ${over ? "bg-red-500" : percent > 80 ? "bg-amber-400" : "bg-emerald-500"}`}
                          style={{ width: `${percent}%` }}
                        />
                      </div>
                    ) : null}
                  </button>
                );
              })}
            </div>
          ))}

        {selectedId && tripsLoaded && !selectedTrip && (
          <div className="rounded-[2rem] bg-white p-6 text-center text-sm text-slate-500 shadow-sm">
            האירוע לא נמצא.
          </div>
        )}

        {selectedTrip && summary && (
          <>
            <div className="rounded-[2rem] bg-white p-5 shadow-md">
              <div className="flex items-start justify-between">
                <div>
                  <div className="text-xl font-bold">{summary.name}</div>
                  <div className="text-sm text-slate-500">
                    {formatDate(summary.start_date)} – {formatDate(summary.end_date)}
                    {summary.is_active && summary.current_day > 0 && (
                      <> · יום {summary.current_day} מתוך {summary.total_days}</>
                    )}
                  </div>
                </div>
                <div className="flex gap-2 text-slate-400">
                  <button onClick={() => openEdit(selectedTrip)} className="hover:text-sky-600" aria-label="עריכת טיול">
                    <Pencil size={16} />
                  </button>
                  <button onClick={() => removeTrip(selectedTrip)} className="hover:text-red-500" aria-label="מחיקת טיול">
                    <Trash2 size={16} />
                  </button>
                </div>
              </div>

              <div className="mt-4 text-center">
                <div className="text-sm text-slate-500">הוצאות בטיול</div>
                <div className="text-4xl font-bold text-rose-500">{formatCurrency(summary.expenses_total)}</div>
                {summary.budget ? (
                  <div className="text-sm text-slate-500">מתוך תקציב של {formatCurrency(summary.budget)}</div>
                ) : (
                  <div className="text-sm text-slate-400">לא הוגדר תקציב</div>
                )}
              </div>

              {summary.budget ? (
                <div className="mt-4">
                  <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={`h-full rounded-full ${overBudget ? "bg-red-500" : usedPercent > 80 ? "bg-amber-400" : "bg-emerald-500"}`}
                      style={{ width: `${Math.min(usedPercent, 100)}%` }}
                    />
                  </div>
                  <div className={`mt-2 text-center text-sm font-semibold ${overBudget ? "text-red-600" : "text-emerald-700"}`}>
                    {overBudget
                      ? `חריגה של ${formatCurrency(-(summary.remaining ?? 0))}`
                      : `נשאר ${formatCurrency(summary.remaining ?? 0)} (${Math.round(usedPercent)}% נוצל)`}
                  </div>
                </div>
              ) : null}
            </div>

            <form onSubmit={sendQuickText} className="rounded-[2rem] bg-white p-4 shadow-sm">
              <div className="mb-2 text-sm font-medium text-slate-500">הוספה מהירה לטיול</div>
              <div className="flex gap-2">
                <input
                  value={quickText}
                  onChange={(e) => setQuickText(e.target.value)}
                  placeholder="למשל: גולאש 60"
                  className="flex-1 rounded-xl border border-slate-200 px-3 py-2"
                />
                <button
                  type="submit"
                  disabled={quickSending}
                  className="rounded-xl bg-sky-600 px-3 text-white disabled:opacity-50"
                  aria-label="הוספה"
                >
                  <Send size={18} />
                </button>
              </div>
              {quickResult && (
                <div className={`mt-2 text-sm ${quickResult.ok ? "text-emerald-700" : "text-red-600"}`}>
                  {quickResult.message}
                </div>
              )}
            </form>

            {summary.categories.length > 0 && (
              <div className="rounded-[2rem] bg-white p-4 shadow-sm">
                <div className="mb-3 text-lg font-semibold">לפי קטגוריה</div>
                <div className="space-y-2">
                  {summary.categories.map((c) => (
                    <div key={c.category}>
                      <div className="flex justify-between text-sm">
                        <span>{c.category}</span>
                        <span className="font-semibold">{formatCurrency(c.amount)}</span>
                      </div>
                      <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                        <div
                          className="h-full rounded-full bg-sky-500"
                          style={{
                            width: `${summary.expenses_total ? (c.amount / summary.expenses_total) * 100 : 0}%`,
                          }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="rounded-[2rem] bg-white p-4 shadow-sm">
              <div className="mb-3 text-lg font-semibold">רשומות ({transactions.length})</div>
              {transactions.length === 0 ? (
                <div className="text-sm text-slate-400">עוד אין רשומות בטיול.</div>
              ) : (
                <div className="divide-y divide-slate-100">
                  {transactions.map((tx) => (
                    <div key={tx.id} className="flex items-center justify-between py-2">
                      <div>
                        <div className="font-medium">{tx.description}</div>
                        <div className="text-xs text-slate-400">
                          {tx.date} · {tx.category}
                        </div>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className={`font-semibold ${tx.type === "income" ? "text-emerald-600" : "text-rose-500"}`}>
                          {formatCurrency(tx.amount)}
                        </span>
                        <button
                          onClick={() => deleteTransaction(tx.id)}
                          className="text-slate-300 hover:text-red-500"
                          aria-label="מחיקה"
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        )}
      </div>

      {formOpen && (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/30 sm:items-center">
          <div className="w-full max-w-md space-y-3 rounded-t-[2rem] bg-white p-5 shadow-xl sm:rounded-[2rem]">
            <div className="flex items-center justify-between">
              <div className="text-lg font-bold">{editingId ? "עריכת אירוע" : "אירוע חדש"}</div>
              <button onClick={() => setFormOpen(false)} className="text-slate-400" aria-label="סגירה">
                <X size={18} />
              </button>
            </div>

            <label className="block text-sm">
              שם האירוע
              <input
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="בודפשט"
                className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="block text-sm">
                מתאריך
                <input
                  type="date"
                  value={form.start_date}
                  onChange={(e) => setForm({ ...form, start_date: e.target.value })}
                  className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2"
                />
              </label>
              <label className="block text-sm">
                עד תאריך
                <input
                  type="date"
                  value={form.end_date}
                  onChange={(e) => setForm({ ...form, end_date: e.target.value })}
                  className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2"
                />
              </label>
            </div>
            <label className="block text-sm">
              תקציב בשקלים (לא חובה)
              <input
                type="number"
                inputMode="decimal"
                value={form.budget}
                onChange={(e) => setForm({ ...form, budget: e.target.value })}
                placeholder="3000"
                className="mt-1 w-full rounded-xl border border-slate-200 px-3 py-2"
              />
            </label>

            {formError && <div className="text-sm text-red-600">{formError}</div>}

            <button
              onClick={saveTrip}
              className="flex w-full items-center justify-center gap-2 rounded-2xl bg-sky-600 py-3 font-semibold text-white hover:bg-sky-700"
            >
              <Check size={18} />
              שמירה
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
