---
title: SunSentry
emoji: ☀️
colorFrom: yellow
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Data checks and fault alerts for commercial solar plants
---

# SunSentry

Upload a solar plant's meter and weather data; SunSentry checks data quality day by day, learns the
expected daily energy (physics model + random forest), and flags outages, underperformance and data problems.

- Back-end: FastAPI around the `solarcheck` Python pipeline (pandas, pvlib, scikit-learn).
- Front-end: React (Vite), prebuilt into `web/dist`.
- Demo sites: NREL PVDAQ systems 1283 (2013–2014) and 1433 (2015).

A PSDS course project. Data: NREL PVDAQ public datasets.
