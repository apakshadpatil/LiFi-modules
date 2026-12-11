import tkinter as tk
from tkinter import ttk, messagebox
import threading
import time
import serial
import serial.tools.list_ports

BAUD_RATE = 115200

def text_to_ascii_values(message):
    if any(ord(character) > 127 for character in message):
        raise ValueError("Only standard ASCII characters (code points 0-127) are supported.")
    return [ord(character) for character in message]


def message_frame_to_hex(ascii_values):
    return bytes([0xAA] + ascii_values).hex().upper()


def ascii_character_rows(message):
    ascii_values = text_to_ascii_values(message)
    rows = []
    special_names = {" ": "<SPACE>", "\n": "<LF>", "\r": "<CR>", "\t": "<TAB>"}
    for index, (character, value) in enumerate(zip(message, ascii_values), start=1):
        display_character = special_names.get(character, character if character.isprintable() else f"<{value:02X}>")
        rows.append((index, display_character, value, f"{value:08b}"))
    return rows


class TransmitterApp:
    def __init__(self, root):
        self.root = root
        self.configure_theme(root)
        root.title("NeoPixel Matrix Transmitter")
        root.geometry("820x680")
        root.minsize(700, 540)
        self.busy = False
        self.current_tx_row = None

        top = ttk.Frame(root, padding=12)
        top.pack(fill="x")
        ttk.Label(top, text="Arduino COM port:").grid(row=0, column=0, sticky="w")
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, width=14, state="readonly")
        self.port_box.grid(row=0, column=1, padx=6)
        ttk.Button(top, text="Refresh", command=self.refresh_ports).grid(row=0, column=2, padx=4)
        ttk.Label(top, text="Bit duration (ms):").grid(row=0, column=3, padx=(16, 5))
        self.duration_var = tk.StringVar(value="200")
        ttk.Entry(top, textvariable=self.duration_var, width=8).grid(row=0, column=4)

        ttk.Label(root, text="Type the message you want to transmit:", padding=(12, 2)).pack(anchor="w")
        self.message = tk.Text(
            root, height=4, wrap="word", font=("Segoe UI", 12),
            bg="#151827", fg="#F4F5FF", insertbackground="#00E5FF",
            selectbackground="#FF4D9D", selectforeground="#080A10",
            relief="flat", padx=8, pady=8
        )
        self.message.pack(fill="x", padx=12, pady=(3, 8))
        self.message.insert("1.0", "A")
        self.message.edit_modified(False)
        self.message.bind("<<Modified>>", self.on_message_modified)

        buttons = ttk.Frame(root, padding=(12, 0, 12, 8))
        buttons.pack(fill="x")
        self.send_button = ttk.Button(buttons, text="Send once", command=self.send)
        self.send_button.pack(side="left", padx=8)

        self.test_button = ttk.Button(buttons, text="Test OFF (2s)", command=self.test_off)
        self.test_button.pack(side="left", padx=8)

        frame = ttk.LabelFrame(root, text="ASCII decimal and binary per character", padding=10)
        frame.pack(fill="both", expand=True, padx=12, pady=5)
        self.preview_hint = tk.StringVar(value="Type an ASCII message to see each character's values.")
        ttk.Label(frame, textvariable=self.preview_hint, style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill="both", expand=True)
        columns = ("index", "character", "decimal", "binary")
        self.preview = ttk.Treeview(table_frame, columns=columns, show="headings", height=12)
        self.preview.heading("index", text="#")
        self.preview.heading("character", text="ASCII character")
        self.preview.heading("decimal", text="Decimal")
        self.preview.heading("binary", text="8-bit binary")
        self.preview.column("index", width=55, anchor="center", stretch=False)
        self.preview.column("character", width=180, anchor="center")
        self.preview.column("decimal", width=130, anchor="center")
        self.preview.column("binary", width=180, anchor="center")
        self.preview.tag_configure("row_even", background="#151827", foreground="#E9E9F2")
        self.preview.tag_configure("row_odd", background="#1B1F30", foreground="#E9E9F2")
        self.preview.tag_configure("tx_current", background="#FF4D9D", foreground="#080A10")
        self.preview.tag_configure("tx_done", background="#164E46", foreground="#8FFFE1")
        self.preview.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.preview.yview)
        scrollbar.pack(side="right", fill="y")
        self.preview.configure(yscrollcommand=scrollbar.set)

        self.status = tk.StringVar(value="Idle — select the transmitter Arduino's COM port.")
        ttk.Label(root, textvariable=self.status, style="Accent.TLabel", padding=12, wraplength=780).pack(anchor="w")
        self.timing_stats = tk.StringVar(value="Timing stats will appear after a transmission.")
        ttk.Label(root, textvariable=self.timing_stats, style="Stats.TLabel", padding=(12, 0, 12, 12), wraplength=780).pack(anchor="w")

        self.refresh_ports()
        self.update_preview()
        root.protocol("WM_DELETE_WINDOW", root.destroy)

    def configure_theme(self, root):
        background = "#0A0B10"
        panel = "#121521"
        foreground = "#F4F5FF"
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        root.configure(background=background)
        style.configure(".", background=background, foreground=foreground, font=("Segoe UI", 10))
        style.configure("TFrame", background=background)
        style.configure("TLabel", background=background, foreground=foreground)
        style.configure("Muted.TLabel", foreground="#A8AEC4")
        style.configure("Accent.TLabel", foreground="#00E5FF", font=("Segoe UI", 10, "bold"))
        style.configure("Stats.TLabel", foreground="#8FFFE1", font=("Consolas", 9))
        style.configure("TLabelframe", background=background, bordercolor="#6D4AFF", relief="solid")
        style.configure("TLabelframe.Label", background=background, foreground="#FF4D9D", font=("Segoe UI", 10, "bold"))
        style.configure("TButton", background="#6D4AFF", foreground=foreground, padding=(12, 7), borderwidth=0)
        style.map(
            "TButton",
            background=[("disabled", "#292638"), ("pressed", "#5033B5"), ("active", "#FF4D9D")],
            foreground=[("disabled", "#858599"), ("active", "#080A10")]
        )
        style.configure("TEntry", fieldbackground=panel, foreground=foreground, insertcolor="#00E5FF")
        style.configure("TCombobox", fieldbackground=panel, foreground=foreground, background="#6D4AFF", arrowcolor="#00E5FF")
        style.map("TCombobox", fieldbackground=[("readonly", panel)], foreground=[("readonly", foreground)])
        style.configure(
            "Treeview", background=panel, fieldbackground=panel, foreground=foreground,
            rowheight=28, bordercolor="#302B4B", relief="flat"
        )
        style.configure("Treeview.Heading", background="#292347", foreground="#00E5FF", font=("Segoe UI", 10, "bold"))
        style.map("Treeview", background=[("selected", "#FF4D9D")], foreground=[("selected", "#080A10")])

    def refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self.port_box["values"] = ports
        if self.port_var.get() not in ports:
            self.port_var.set(ports[0] if ports else "")
        self.status.set("Select the transmitter Arduino's COM port.")

    def update_preview(self):
        msg = self.message.get("1.0", "end-1c")
        try:
            rows = ascii_character_rows(msg)
        except ValueError:
            rows = []
        children = self.preview.get_children()
        if children:
            self.preview.delete(*children)
        self.current_tx_row = None
        for index, character, decimal, binary in rows:
            row_tag = "row_even" if index % 2 == 0 else "row_odd"
            self.preview.insert("", "end", iid=str(index - 1), values=(index, character, decimal, binary), tags=(row_tag,))
        if msg and not rows:
            self.preview_hint.set("Only standard ASCII characters (0-127) are supported.")
        elif rows:
            self.preview_hint.set(f"Starter bits 10101010 will be sent first. {len(rows)} character(s) shown below.")
        else:
            self.preview_hint.set("Type an ASCII message to see each character's values.")

    def on_message_modified(self, event):
        if event.widget is self.message and self.message.edit_modified():
            self.message.edit_modified(False)
            self.update_preview()

    def mark_character_transmitting(self, index, bit_number):
        if not (0 <= index < len(self.preview.get_children())):
            return
        row_id = str(index)
        if self.current_tx_row != index:
            if self.current_tx_row is not None and self.preview.exists(str(self.current_tx_row)):
                self.preview.item(str(self.current_tx_row), tags=("tx_done",))
            self.current_tx_row = index
            self.preview.item(row_id, tags=("tx_current",))
            self.preview.see(row_id)
        self.status.set(
            f"Estimated progress: character {index + 1} of {len(self.preview.get_children())}, "
            f"bit {bit_number} of 8..."
        )

    def test_off(self):
        if self.busy:
            return
        port = self.port_var.get().strip()
        if not port:
            messagebox.showerror("COM port", "Select the transmitter Arduino COM port.")
            return

        # A zero byte holds the matrix off for 8 bits, or 2 seconds total.
        test_hex = "00"
        test_duration = 250

        self.busy = True
        self.active_message_char_count = 0
        self.send_button.configure(state="disabled")
        self.test_button.configure(state="disabled")
        self.message.configure(state="disabled")
        self.status.set("Testing matrix OFF for 2 seconds...")
        threading.Thread(target=self.transmit_worker, args=(port, test_hex, 8, test_duration, 0.0, 0), daemon=True).start()

    def send(self):
        if self.busy:
            return
        port = self.port_var.get().strip()
        msg = self.message.get("1.0", "end-1c")
        if not port:
            messagebox.showerror("COM port", "Select the transmitter Arduino COM port.")
            return
        if not msg:
            messagebox.showerror("Message", "Type a message first.")
            return
        try:
            duration = int(self.duration_var.get())
            if not 20 <= duration <= 5000:
                raise ValueError
        except ValueError:
            messagebox.showerror("Bit duration", "Enter a duration from 20 to 5000 milliseconds.")
            return

        conversion_started = time.perf_counter()
        try:
            ascii_values = text_to_ascii_values(msg)
        except ValueError as exc:
            messagebox.showerror("Unsupported character", str(exc))
            return
        if len(ascii_values) > 224:
            messagebox.showerror("Message too long", "Please send a shorter message (224 ASCII characters maximum; the starter byte uses the 225th byte).")
            return
        serial_hex = message_frame_to_hex(ascii_values)
        conversion_ms = (time.perf_counter() - conversion_started) * 1000

        bit_count = (len(ascii_values) + 1) * 8
        self.busy = True
        self.active_message_char_count = len(ascii_values)
        self.current_tx_row = None
        self.reset_transmission_row_tags()
        self.message.configure(state="disabled")
        self.send_button.configure(state="disabled")
        self.test_button.configure(state="disabled")
        self.status.set("Connecting to Arduino; this message will be sent once...")
        self.timing_stats.set(
            f"Conversion: {conversion_ms:.3f} ms | requested bit interval: {duration} ms | "
            f"estimated transmission: {bit_count * duration / 1000:.3f} s ({bit_count} bits)"
        )
        threading.Thread(
            target=self.transmit_worker,
            args=(port, serial_hex, bit_count, duration, conversion_ms, len(ascii_values)),
            daemon=True
        ).start()

    def transmit_worker(self, port, hex_data, bit_count, duration, conversion_ms, message_char_count):
        try:
            with serial.Serial(port, BAUD_RATE, timeout=1, write_timeout=3) as ser:
                time.sleep(2)  # Opening the port may reset the Arduino.
                ser.reset_input_buffer()
                transmission_started = time.perf_counter()
                ser.write(f"{hex_data}|{duration}\n".encode("ascii"))
                ser.flush()
                if message_char_count:
                    self.root.after(
                        0,
                        self.start_transmission_progress,
                        message_char_count,
                        duration,
                        transmission_started
                    )

                deadline = time.perf_counter() + (bit_count * duration / 1000) + 10
                done = False
                total_ms = 0.0
                average_interval_ms = 0.0
                timing_source = ""
                while time.perf_counter() < deadline:
                    line = ser.readline().decode("utf-8", errors="ignore").strip()
                    if line == "DONE":
                        total_ms = (time.perf_counter() - transmission_started) * 1000
                        average_interval_ms = total_ms / bit_count
                        timing_source = "host estimate; upload updated sketch for Arduino timing"
                        done = True
                        break
                    if line.startswith("DONE|"):
                        fields = line.split("|")
                        if len(fields) != 4:
                            raise RuntimeError(f"Invalid Arduino timing response: {line}")
                        reported_bits, elapsed_ms, average_interval_us = map(int, fields[1:])
                        if reported_bits != bit_count or elapsed_ms < 0 or average_interval_us < 0:
                            raise RuntimeError(f"Invalid Arduino timing values: {line}")
                        total_ms = float(elapsed_ms)
                        average_interval_ms = average_interval_us / 1000
                        timing_source = "measured by Arduino"
                        done = True
                        break
                    if line.startswith("ERROR:"):
                        raise RuntimeError(line)
                if not done:
                    raise RuntimeError("Arduino did not confirm completion. Check the COM port and uploaded sketch.")
            self.root.after(
                0,
                lambda: self.finish(
                    True, bit_count, duration, "", conversion_ms, total_ms,
                        average_interval_ms, timing_source
                )
            )
        except Exception as exc:
            error = str(exc)
            if "PermissionError" in error or "Access is denied" in error:
                error = (
                    f"Windows denied access to {port}. Close the Arduino IDE Serial Monitor/Serial Plotter "
                    "and any other program using this COM port, then click Refresh and try again."
                )
            self.root.after(0, lambda error=error: self.finish(False, 0, 0, error, conversion_ms))

    def start_transmission_progress(self, character_count, duration, started_at):
        self.update_transmission_progress(character_count, duration, started_at)

    def update_transmission_progress(self, character_count, duration, started_at):
        if not self.busy or character_count <= 0:
            return
        elapsed = max(0.0, time.perf_counter() - started_at)
        bit_duration = duration / 1000
        frame_bit_count = (character_count + 1) * 8
        frame_bit_index = min(int(elapsed / bit_duration), frame_bit_count - 1)
        byte_index = frame_bit_index // 8
        if byte_index == 0:
            self.status.set("Estimated progress: transmitting starter bits 10101010...")
        else:
            character_index = min(byte_index - 1, character_count - 1)
            self.mark_character_transmitting(character_index, frame_bit_index % 8 + 1)
        if elapsed < frame_bit_count * bit_duration:
            self.root.after(40, self.update_transmission_progress, character_count, duration, started_at)

    def reset_transmission_row_tags(self):
        for index, row_id in enumerate(self.preview.get_children()):
            tag = "row_even" if index % 2 == 0 else "row_odd"
            self.preview.item(row_id, tags=(tag,))

    def finish(self, success, count, duration, error, conversion_ms=0.0, total_ms=0.0, average_interval_ms=0.0, timing_source=""):
        self.busy = False
        self.send_button.configure(state="normal")
        self.test_button.configure(state="normal")
        self.message.configure(state="normal")
        if success:
            self.status.set(f"Sent {count} bits at {duration} ms per bit. Transmitter LED is now idle.")
            self.timing_stats.set(
                f"Conversion: {conversion_ms:.3f} ms | transmission: {total_ms:.3f} ms | "
                f"average interval between bits: {average_interval_ms:.3f} ms ({timing_source})"
            )
            if self.active_message_char_count:
                for index, row_id in enumerate(self.preview.get_children()):
                    self.preview.item(row_id, tags=("tx_done",))
            else:
                self.reset_transmission_row_tags()
        else:
            self.status.set("Transmission failed.")
            if self.current_tx_row is not None and self.preview.exists(str(self.current_tx_row)):
                index = self.current_tx_row
                tag = "row_even" if index % 2 == 0 else "row_odd"
                self.preview.item(str(index), tags=(tag,))
            if not self.active_message_char_count:
                self.reset_transmission_row_tags()
            messagebox.showerror("Transmission error", error)
        self.current_tx_row = None
        self.active_message_char_count = 0

if __name__ == "__main__":
    root = tk.Tk()
    app = TransmitterApp(root)
    root.mainloop()
