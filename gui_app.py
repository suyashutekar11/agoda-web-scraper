"""
Tkinter front-end for the Agoda hotel-data scraper.
Lets the user pick an input Excel file, a row range, an output file, and
control the scrape with Start/Stop buttons while watching live progress.
"""

import os
import sys
import threading
import traceback
from datetime import datetime

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import agoda_scraper_core as core


class ScraperApp(tk.Tk):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.title("Agoda Hotel Data Scraper")
        self.geometry("900x620")
        self.minsize(820, 560)

        self.input_path = tk.StringVar()
        self.output_path = tk.StringVar()
        self.start_row = tk.StringVar(value="1")
        self.end_row = tk.StringVar(value="")
        self.headless = tk.BooleanVar(value=False)
        self.status_text = tk.StringVar(value="Idle.")

        self.worker_thread = None
        self.stop_requested = False
        self.total_rows_in_file = 0
        self.row_item_ids = {}

        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        """Request a stop before closing if a scrape is still running, otherwise close immediately."""
        if self.worker_thread is not None and self.worker_thread.is_alive():
            self.stop_requested = True
            if messagebox.askokcancel(
                "Scrape running",
                "A scrape is still running. Click OK to stop it and close, or Cancel to keep it running."
            ):
                self.destroy()
        else:
            self.destroy()

    def _build_layout(self):
        """Construct and place every widget in the main window."""
        pad = {"padx": 8, "pady": 6}

        file_frame = ttk.LabelFrame(self, text="Input / Output")
        file_frame.pack(fill="x", **pad)

        ttk.Label(file_frame, text="Input Excel file:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(file_frame, textvariable=self.input_path, width=70).grid(row=0, column=1, padx=6, pady=4, sticky="we")
        ttk.Button(file_frame, text="Browse...", command=self.browse_input).grid(row=0, column=2, padx=6, pady=4)

        ttk.Label(file_frame, text="Output Excel file:").grid(row=1, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(file_frame, textvariable=self.output_path, width=70).grid(row=1, column=1, padx=6, pady=4, sticky="we")
        ttk.Button(file_frame, text="Browse...", command=self.browse_output).grid(row=1, column=2, padx=6, pady=4)

        file_frame.columnconfigure(1, weight=1)

        range_frame = ttk.LabelFrame(self, text="Row Range")
        range_frame.pack(fill="x", **pad)

        ttk.Label(range_frame, text="Start row:").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(range_frame, textvariable=self.start_row, width=10).grid(row=0, column=1, padx=6, pady=4, sticky="w")

        ttk.Label(range_frame, text="End row:").grid(row=0, column=2, sticky="w", padx=6, pady=4)
        ttk.Entry(range_frame, textvariable=self.end_row, width=10).grid(row=0, column=3, padx=6, pady=4, sticky="w")

        self.row_info_label = ttk.Label(range_frame, text="Rows are 1-based and match your Excel data rows (row 1 = first hotel, header excluded).")
        self.row_info_label.grid(row=1, column=0, columnspan=4, sticky="w", padx=6, pady=2)

        ttk.Checkbutton(range_frame, text="Run browser headless (no visible window)",
                         variable=self.headless).grid(row=2, column=0, columnspan=4, sticky="w", padx=6, pady=4)

        control_frame = ttk.Frame(self)
        control_frame.pack(fill="x", **pad)

        self.start_btn = ttk.Button(control_frame, text="Start", command=self.start_scrape)
        self.start_btn.pack(side="left", padx=6)

        self.stop_btn = ttk.Button(control_frame, text="Stop", command=self.request_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)

        self.progress = ttk.Progressbar(control_frame, orient="horizontal", mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=12)

        status_frame = ttk.LabelFrame(self, text="Status")
        status_frame.pack(fill="x", **pad)
        ttk.Label(status_frame, textvariable=self.status_text, wraplength=860).pack(anchor="w", padx=6, pady=4)

        table_frame = ttk.LabelFrame(self, text="Progress (completed and pending rows)")
        table_frame.pack(fill="both", expand=True, **pad)

        columns = ("row", "hotel", "status", "matched_name", "method", "score")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=14)
        headings = {
            "row": "Row", "hotel": "Hotel (input)", "status": "Status",
            "matched_name": "Matched Name", "method": "Method", "score": "Score",
        }
        widths = {"row": 50, "hotel": 220, "status": 80, "matched_name": 260, "method": 110, "score": 60}
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor="w")
        self.tree.pack(fill="both", expand=True, side="left")

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)

        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=False, **pad)
        self.log_box = tk.Text(log_frame, height=6, state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True, padx=6, pady=4)

    def browse_input(self):
        """Open a file dialog to choose the input Excel file."""
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx *.xls")])
        if path:
            self.input_path.set(path)
            if not self.output_path.get():
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                base_dir = os.path.dirname(path)
                self.output_path.set(os.path.join(base_dir, f"output_{stamp}.xlsx"))
            self._preview_row_count(path)

    def browse_output(self):
        """Open a save-as dialog to choose where the output Excel file goes."""
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel files", "*.xlsx")])
        if path:
            self.output_path.set(path)

    def _preview_row_count(self, path):
        """Read just the row count of the chosen input file and prefill the end row."""
        try:
            import pandas as pd
            df = pd.read_excel(path)
            self.total_rows_in_file = len(df)
            if not self.end_row.get():
                self.end_row.set(str(self.total_rows_in_file))
            self.row_info_label.config(
                text=f"File has {self.total_rows_in_file} data row(s). "
                     f"Row 1 = first hotel after the header."
            )
        except Exception as e:
            messagebox.showwarning("Could not read file", f"Could not preview row count: {e}")

    def _read_hotel_names_for_range(self, path, start_row, end_row):
        """Read the HotelName column for the given 1-based row range, for table prefill."""
        names = {}
        try:
            import pandas as pd
            df = pd.read_excel(path)
            if "HotelName" not in df.columns:
                return names
            start_idx = max(start_row - 1, 0)
            end_idx = min(end_row, len(df))
            for offset, value in enumerate(df["HotelName"].iloc[start_idx:end_idx]):
                names[start_idx + offset + 1] = str(value).strip()
        except Exception:
            pass
        return names

    def start_scrape(self):
        """Validate inputs and launch the scrape on a background thread."""
        input_path = self.input_path.get().strip()
        output_path = self.output_path.get().strip()

        if not input_path or not os.path.isfile(input_path):
            messagebox.showerror("Missing input", "Please choose a valid input Excel file.")
            return
        if not output_path:
            messagebox.showerror("Missing output", "Please choose where to save the output Excel file.")
            return

        try:
            start_row = int(self.start_row.get().strip())
            end_row = int(self.end_row.get().strip())
        except ValueError:
            messagebox.showerror("Invalid row range", "Start row and end row must be whole numbers.")
            return

        if start_row < 1 or end_row < start_row:
            messagebox.showerror("Invalid row range", "Start row must be >= 1 and end row must be >= start row.")
            return

        self.tree.delete(*self.tree.get_children())
        self.row_item_ids = {}
        pending_names = self._read_hotel_names_for_range(input_path, start_row, end_row)
        for r in range(start_row, end_row + 1):
            name = pending_names.get(r, "")
            item_id = self.tree.insert("", "end", values=(r, name, "PENDING", "", "", ""))
            self.row_item_ids[r] = item_id

        self.progress["value"] = 0
        self.progress["maximum"] = max(end_row - start_row + 1, 1)
        self._set_log_text("")
        self.stop_requested = False

        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.status_text.set("Starting...")

        self.worker_thread = threading.Thread(
            target=self._run_worker,
            args=(input_path, output_path, start_row, end_row, self.headless.get()),
            daemon=True,
        )
        self.worker_thread.start()

    def request_stop(self):
        """Flag the running scrape to stop after the current hotel finishes."""
        self.stop_requested = True
        self.stop_btn.config(state="disabled")
        self.status_text.set("Stop requested - finishing current hotel, then stopping...")

    def _run_worker(self, input_path, output_path, start_row, end_row, headless):
        """Background-thread entry point: runs run_scrape() and reports back to the UI thread."""
        try:
            core.run_scrape(
                input_path=input_path,
                output_path=output_path,
                start_row=start_row,
                end_row=end_row,
                headless=headless,
                stop_flag=lambda: self.stop_requested,
                on_row_done=self._on_row_done_threadsafe,
                on_status=self._on_status_threadsafe,
                on_log=self._on_log_threadsafe,
            )
        except Exception as e:
            tb = traceback.format_exc()
            self._safe_after(lambda: self._on_fatal_error(str(e), tb))
        finally:
            self._safe_after(self._on_worker_finished)

    def _safe_after(self, func):
        """Schedule func on the Tk main loop, ignoring the case where the window is already gone."""
        try:
            self.after(0, func)
        except RuntimeError:
            pass

    def _on_row_done_threadsafe(self, row_number, total_rows, result, meta):
        """Schedule a progress-table update on the Tkinter main thread."""
        self._safe_after(lambda: self._on_row_done(row_number, total_rows, result, meta))

    def _on_status_threadsafe(self, message):
        """Schedule a status-label update on the Tkinter main thread."""
        self._safe_after(lambda: self.status_text.set(message))

    def _on_log_threadsafe(self, message):
        """Schedule a log-line append on the Tkinter main thread."""
        self._safe_after(lambda: self._append_log(message))

    def _on_row_done(self, row_number, total_rows, result, meta):
        """Update the matching PENDING row in the progress table and advance the progress bar."""
        item_id = self.row_item_ids.get(row_number)
        values = (
            row_number,
            result.get("HotelName", ""),
            result.get("Status", ""),
            meta.get("matched_name", ""),
            meta.get("method", ""),
            meta.get("score", ""),
        )
        if item_id is not None:
            self.tree.item(item_id, values=values)
            self.tree.see(item_id)
        else:
            self.tree.insert("", "end", values=values)
        self.progress["value"] = self.progress["value"] + 1

    def _append_log(self, message):
        """Append a line to the log text box, scrolled to the bottom."""
        self.log_box.config(state="normal")
        self.log_box.insert("end", message + "\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def _set_log_text(self, text):
        """Replace all log text contents."""
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("end", text)
        self.log_box.config(state="disabled")

    def _on_fatal_error(self, message, tb):
        """Show a fatal error dialog and log the traceback."""
        self._append_log(f"FATAL ERROR: {message}")
        self._append_log(tb)
        messagebox.showerror("Scrape failed", message)
        self.status_text.set(f"Failed: {message}")

    def _on_worker_finished(self):
        """Reset button states once the background scrape thread has exited."""
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        if not self.stop_requested:
            self.status_text.set(self.status_text.get())


def main():
    app = ScraperApp()
    app.mainloop()


if __name__ == "__main__":
    main()
