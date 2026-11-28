"""Streamlit-felület a teremfoglaló API-hoz.

Indítás: ``streamlit run frontend/app.py``. A backend címe a ``BACKEND_URL`` környezeti
változóból vagy a Streamlit secrets-ből jön.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta, timezone

import pandas as pd
import streamlit as st

from api_client import ApiClient, ApiError


def backend_url() -> str:
    """Backend címe: környezeti változó, majd Streamlit secrets, végül helyi alapérték."""
    env = os.getenv("BACKEND_URL")
    if env:
        return env
    try:
        return st.secrets["BACKEND_URL"]
    except (KeyError, FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        return "http://127.0.0.1:8000"


st.set_page_config(page_title="Teremfoglaló", page_icon="🏫", layout="wide")
client = ApiClient(backend_url(), timeout=float(os.getenv("API_TIMEOUT", "20")))


@st.cache_data(ttl=60, show_spinner=False)
def cached_rooms(base: str) -> list[dict]:
    """Termek listája rövid gyorsítótárral; írás után kézzel ürítjük."""
    return ApiClient(base).rooms()


def invalidate() -> None:
    """Gyorsítótár ürítése adatmódosítás után."""
    cached_rooms.clear()


def to_utc_iso(day: date, at: time) -> str:
    return datetime.combine(day, at, tzinfo=timezone.utc).isoformat()


def show_error(exc: ApiError) -> None:
    st.error(f"Hiba: {exc}")


st.title("🏫 Teremfoglaló rendszer")
st.caption("Minden időpont UTC-ben értendő.")

try:
    rooms = cached_rooms(client.base_url)
except ApiError as exc:
    show_error(exc)
    st.stop()

if not rooms:
    st.info("Még nincs terem az adatbázisban. Vegyen fel egyet a „Termek” fülön.")
room_by_id = {r["id"]: r for r in rooms}
room_label = {r["id"]: f'{r["name"]} ({r["capacity"]} fő)' for r in rooms}

tab_list, tab_new, tab_stats, tab_rooms = st.tabs(
    ["📋 Foglalások", "➕ Új foglalás", "📊 Kihasználtság", "🚪 Termek"]
)

# --- Foglalások listája ------------------------------------------------------------
with tab_list:
    col1, col2, col3 = st.columns(3)
    room_filter = col1.selectbox(
        "Terem", options=[None, *room_by_id], format_func=lambda i: "Mind" if i is None else room_label[i]
    )
    day_from = col2.date_input("Ettől", value=date.today())
    day_to = col3.date_input("Eddig", value=date.today() + timedelta(days=7))
    try:
        bookings = client.bookings(
            room_id=room_filter,
            date_from=to_utc_iso(day_from, time(0)),
            date_to=to_utc_iso(day_to, time(23, 59)),
        )
    except ApiError as exc:
        show_error(exc)
        bookings = []
    if not bookings:
        st.info("Nincs foglalás a megadott szűrésre.")
    else:
        df = pd.DataFrame(bookings)
        df["terem"] = df["room_id"].map(lambda i: room_by_id.get(i, {}).get("name", i))
        df["kezdet"] = pd.to_datetime(df["start_at"]).dt.strftime("%Y-%m-%d %H:%M")
        df["vég"] = pd.to_datetime(df["end_at"]).dt.strftime("%H:%M")
        st.dataframe(
            df[["id", "terem", "title", "organizer", "attendees", "kezdet", "vég"]].rename(
                columns={"title": "cím", "organizer": "szervező", "attendees": "létszám"}
            ),
            hide_index=True,
            width="stretch",
        )
        with st.form("cancel"):
            cancel_id = st.selectbox("Lemondandó foglalás", options=df["id"].tolist())
            if st.form_submit_button("Lemondás"):
                try:
                    client.cancel_booking(int(cancel_id))
                    st.success(f"A(z) {cancel_id} foglalás lemondva.")
                    st.rerun()
                except ApiError as exc:
                    show_error(exc)

# --- Új foglalás ---------------------------------------------------------------------
with tab_new:
    if rooms:
        with st.form("new_booking"):
            room_id = st.selectbox("Terem", options=list(room_by_id), format_func=room_label.get)
            title = st.text_input("Cím", value="Megbeszélés")
            organizer = st.text_input("Szervező", value="")
            attendees = st.number_input("Létszám", min_value=1, max_value=1000, value=10)
            c1, c2, c3 = st.columns(3)
            day = c1.date_input("Nap", value=date.today() + timedelta(days=1))
            start = c2.time_input("Kezdés", value=time(10, 0), step=900)
            end = c3.time_input("Befejezés", value=time(11, 0), step=900)
            only_check = st.checkbox("Csak ellenőrzés (nem ment)")
            submitted = st.form_submit_button("Küldés")
        if submitted:
            payload = {
                "room_id": room_id,
                "title": title,
                "organizer": organizer or "ismeretlen",
                "attendees": int(attendees),
                "start_at": to_utc_iso(day, start),
                "end_at": to_utc_iso(day, end),
            }
            try:
                if only_check:
                    result = client.check_booking(payload)
                    evaluation = result
                    if result["accepted"]:
                        st.success("A foglalás elfogadható.")
                else:
                    created = client.create_booking(payload)
                    invalidate()
                    st.success(f"Foglalás mentve (azonosító: {created['id']}).")
                    evaluation = None
            except ApiError as exc:
                show_error(exc)
                evaluation = exc.payload.get("evaluation") if isinstance(exc.payload, dict) else None
            if evaluation and not evaluation["accepted"]:
                st.warning("Elutasítás okai:\n- " + "\n- ".join(evaluation["reasons"]))
                if evaluation["conflicts"]:
                    st.write("Ütköző foglalások:")
                    st.table(pd.DataFrame(evaluation["conflicts"]))
                if evaluation["alternative_rooms"]:
                    st.write("Javasolt szabad termek ugyanerre az időre:")
                    st.table(pd.DataFrame(evaluation["alternative_rooms"]))
                if evaluation["next_free_start"]:
                    st.info(f"Ebben a teremben legkorábban: {evaluation['next_free_start']}")

# --- Kihasználtság -------------------------------------------------------------------
with tab_stats:
    s1, s2 = st.columns(2)
    stat_from = s1.date_input("Időablak kezdete", value=date.today(), key="sf")
    stat_to = s2.date_input("Időablak vége", value=date.today() + timedelta(days=7), key="st")
    if stat_to <= stat_from:
        st.warning("Az időablak vége legyen a kezdete után.")
    else:
        try:
            stats = client.utilization(to_utc_iso(stat_from, time(0)), to_utc_iso(stat_to, time(0)))
        except ApiError as exc:
            show_error(exc)
            stats = []
        if stats:
            sdf = pd.DataFrame(stats).set_index("room_name")
            st.bar_chart(sdf["utilization_pct"], y_label="Kihasználtság (%)", x_label="Terem")
            m1, m2 = st.columns(2)
            m1.metric("Összes foglalt óra", f'{sdf["booked_hours"].sum():.1f}')
            m2.metric("Foglalások száma", int(sdf["booking_count"].sum()))
            st.dataframe(sdf, width="stretch")
        else:
            st.info("Nincs megjeleníthető adat.")

# --- Termek ---------------------------------------------------------------------------
with tab_rooms:
    if rooms:
        st.dataframe(pd.DataFrame(rooms), hide_index=True, width="stretch")
    with st.form("new_room"):
        name = st.text_input("Teremnév")
        building = st.text_input("Épület")
        capacity = st.number_input("Kapacitás", min_value=1, max_value=1000, value=20)
        projector = st.checkbox("Projektor")
        if st.form_submit_button("Terem felvétele"):
            try:
                client.create_room(
                    {"name": name, "building": building, "capacity": int(capacity), "has_projector": projector}
                )
                invalidate()
                st.success("Terem felvéve.")
                st.rerun()
            except ApiError as exc:
                show_error(exc)
