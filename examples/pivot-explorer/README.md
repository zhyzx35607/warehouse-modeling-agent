# Pivot Explorer walkthrough

This small synthetic dataset has eight sales rows for two months, two regions, and two channels. The walkthrough uploads it through the dashboard's existing saved-dataset flow, then uses that saved dataset in Pivot Explorer.

## Run the dashboard

From the repository root, build the dashboard:

```sh
cd dashboard
npm ci
NODE_OPTIONS=--max-old-space-size=1024 npm run build
cd ..
```

Start the local dashboard server:

```sh
python3 -m warehouse_demo --serve --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/join-datasets`. Under **Upload CSV datasets**, choose `examples/pivot-explorer/sales.csv` from this repository. The upload saves it in the same dataset list used by the other dashboard tools.

## Build, save, reload, and export a pivot

1. Open `http://127.0.0.1:8000/pivot-explorer` and choose `sales.csv` in **Dataset**.
2. Set **Rows** to `Region`, **Columns** to `Month`, **Measure** to `Sales`, and **Aggregation** to **Sum**.
3. Under **Filters**, choose **Add filter**, then set **Field** to `Channel`, **Condition** to **is**, and **Value** to `Online`. Select **Run pivot**.
4. Confirm the displayed table has North totals of 120 for 2025-01 and 150 for 2025-02 (row total 270), South totals of 80 and 90 (row total 170), and a grand total of 440.
5. Enter `Online sales by region and month` under **View name** and select **Save view**. The saved view belongs to `sales.csv`.
6. Reload the page in the browser. The saved view is restored from the URL and the filtered pivot is recalculated against the selected saved dataset. The filter should still read `Channel is Online` and the displayed grand total should remain 440.
7. Select **Download CSV** above the displayed table. The downloaded CSV contains the filtered result and totals.

The fixture contains only invented values and no customer or personal data.

## Run the end-to-end HTTP smoke check

After building the dashboard as above, run this from the repository root in another terminal. It starts the real offline HTTP server on a temporary local port, uploads the fixture through the saved-dataset API used by **Join datasets**, then verifies the filtered query, saved-view reload, and exported CSV:

```sh
python3 scripts/smoke-pivot-explorer.py
```

Expected output:

```text
PASS: saved sales dataset selection, filtered pivot, dataset-linked save/reload, and CSV export
```
