"""Exercise the controls against the same local release used by the dashboard."""

from pathlib import Path

from streamlit.testing.v1 import AppTest


def check_metrics(app, expected):
    assert not app.exception and not app.error
    got = {item.label: item.value for item in app.metric}
    for label, value in expected.items():
        assert got.get(label) == value, (label, got.get(label), value)


app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=30).run()
check_metrics(app, {"Negative-price time": "1,400.00 h", "Negative share": "3.99%"})
app.select_slider(key="market_range").set_range("2025-10", "2025-10").run()
check_metrics(app, {"Negative-price time": "48.00 h", "PV capture price": "€71.73/MWh"})
app.radio[0].set_value("Native 15-minute").run()
check_metrics(app, {"Negative-price time": "49.75 h", "PV capture price": "€70.32/MWh"})
app.select_slider(key="market_range").set_range("2025-09", "2025-09").run()
assert not app.exception and "Native 15-minute prices are available" in app.info[0].value

app.segmented_control(key="section").set_value("Bavaria & grid").run()
check_metrics(app, {"Districts": "96", "PV gross": "35,484.84 MWp"})
app.selectbox(key="district_All regions").set_value("Lichtenfels (09478)").run()
check_metrics(app, {"Districts": "1", "PV gross": "227.67 MWp",
                    "Battery net": "16.89 MW", "Usable storage": "29.61 MWh"})

app.segmented_control(key="section").set_value("Battery economics").run()
check_metrics(app, {"Operating uplift / year": "+€36,334.36",
                    "Delta after capital recovery / year": "−€197,324.73"})
app.selectbox[0].set_value("2022 · stress").run()
check_metrics(app, {"Operating uplift / year": "+€40,140.12"})

app.segmented_control(key="section").set_value("Procurement").run()
check_metrics(app, {"Lowest average cost": "€84.96/MWh", "Lowest P95 daily cost": "€7,851.13", "Days compared": "731"})
app.selectbox[0].set_value("2022").run()
check_metrics(app, {"Lowest average cost": "€182.15/MWh", "Days compared": "365"})
print("All four Streamlit sections and their control interactions passed.")
