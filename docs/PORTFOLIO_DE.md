# Solar, Speicher und Strombeschaffung in Bayern

**Eigenständiges Portfolio-Projekt im Analytics Engineering**

Wie verändern negative Strompreise, Netzanschlussgrenzen und flexible Lasten die Wirtschaftlichkeit von Solarstrom? Ich habe dafür eine Datenpipeline gebaut, die Marktdaten, Anlagenregister und Szenarien in Power BI und Streamlit zusammenführt.

## Mein Beitrag

- Ich habe die historischen Day-Ahead-Preise der Gebotszone Deutschland–Luxemburg für 2022–2025 aufbereitet. In DuckDB und dbt habe ich Stunden- und Viertelstundenwerte getrennt modelliert, die Zeitumstellung geprüft und Kennzahlen aus ihren Zählern und Nennern berechnet.
- Ich habe die installierte PV- und Speicherkapazität für alle 96 bayerischen Landkreise und kreisfreien Städte kartiert. Die Karte verbindet das Marktstammdatenregister über den amtlichen Kreisschlüssel mit den Grenzen des BKG.
- Ich habe zwei Szenariomodelle umgesetzt. Das erste vergleicht eine PV-Anlage mit und ohne Batteriespeicher. Das zweite stellt Spotbeschaffung, einen festen PPA-Block und Spotbeschaffung mit Lastverschiebung gegenüber. Beide Anwendungen verwenden dieselben versionierten Datenmodelle. Ich habe **19 Kennzahlen** zwischen DuckDB, Power BI und Streamlit abgeglichen.

## Was die Untersuchung zeigt

| Fragestellung | Ergebnis aus dem historischen Projekt |
| --- | --- |
| Wie oft war der Strompreis negativ? | Im Oktober 2025 waren es 48 Stunden im Stundenmodell und 49,75 Stunden in den originären Viertelstunden. Die Zeitauflösung beeinflusst die Kennzahl. |
| Was zeigt die Karte? | Der Registerstand vom 2. Dezember 2026 ergibt rund 35,5 GWp PV für Bayern. Vor einer Standortentscheidung würde ich die verfügbare Anschlussleistung beim Netzbetreiber prüfen. |
| Wie verändern Speicher und flexible Lasten die Kosten? | Der modellierte Speicher erhöhte den operativen Cashflow 2024–2025 um rund 36.300 € pro Jahr. Nach annualisierten Investitionskosten betrug der Effekt rund −197.300 € pro Jahr. Die Lastverschiebung senkte im Beschaffungsmodell die Kosten gegenüber Spot um rund 62.000 € über zwei Jahre. Der PPA reduzierte das 95. Perzentil der täglichen Kosten. |

Die Szenarien beruhen auf festgelegten Größen, Kosten und Betriebsregeln. In einem realen Projekt würde ich diese Annahmen mit Anschlussvertrag, Messdaten und konkreten Angeboten abgleichen. Die lokal ausführbare Portfolio-Version verwendet synthetische Eingaben und prüft Datenaufbereitung und Oberfläche aus einem frischen Checkout.

**Werkzeuge** · Python, SQL, DuckDB, dbt, Power BI, DAX, Streamlit  
[Projektübersicht und Startanleitung](../README.md) · [Datenquellen](../data/sources.yml)
