"""A page with the dashboard editor alone, for tests/test_dashboard_editor_browser.py: it keeps the layout as the
dashboards page will, and writes it under the editor. ``?slow=1``: a run takes a second; ``?tick=1``: it reruns by
itself; ``?empty=1``: no chart yet; ``?many=1``: more reports than the list shows at once;
``?small=1``: six low charts a row; ``?full=1``: one chart more than can be added to."""

import json
import time
from dataclasses import asdict

import streamlit as st

from yamlboard.dashboard_editor import Card, Layout, edit

st.set_page_config(layout="wide")
q = st.query_params
CARDS = (Card("c0", "Orders", "line"), Card("c1", "Stock", "bar-stacked"), Card("c2", "Margin", "donut", width=2))
REPORTS = [Card("report:sales", "Sales"), Card("report:html", "<img src=x onerror=alert(1)>", "column"),
           *(Card(f"report:{i}", f"Report {i}", "area") for i in range(12 if "many" in q else 0))]
WORKLIST = [Card("item:1", "Late orders", "bar"), Card("item:2", "Churn", "area")]
START = Layout(3, () if "empty" in q else CARDS)
if "small" in q:
    START = Layout(6, tuple(Card(f"c{i}", "Orders" if not i else f"Chart {i}", k, height=150, note="orders-emea" * (not i))
                            for i, k in enumerate(("column-percent", "", "line", "bar-stacked", "pie", "area"))))
if "full" in q:
    START = Layout(6, tuple(Card(f"c{i}", f"Chart {i}") for i in range(201)))

state = st.session_state
state.setdefault("layout", START)
state.setdefault("columns", 3)


def reset() -> None:
    state["layout"] = START


@st.fragment(run_every=0.15 if "tick" in q else None)
def editor() -> None:
    if "slow" in q:
        time.sleep(1)
    state["runs"] = state.get("runs", 0) + 1
    reports = REPORTS + [Card("report:run", f"Run {state['runs']}")] * ("tick" in q)  # Streamlit skips data that is the same
    if (changed := edit(state["layout"], reports, WORKLIST, "editor")) is not None:
        state["changes"] = state.get("changes", 0) + (changed.cards != state["layout"].cards)
        state["layout"] = changed
    st.button("Reset", on_click=reset)
    told = [asdict(c) for c in state["layout"].cards]
    st.text(json.dumps({"runs": state["runs"], "changes": state.get("changes", 0), "selected": state["layout"].selected,
                        "cards": told}))


editor()
