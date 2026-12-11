import sys
import tkinter as tk
from tkinter import ttk, messagebox
import serial
import serial.tools.list_ports
import threading
import queue
import time

BAUD_RATE = 115200

class LiFiReceiverApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Li-Fi Receiver & Decoder (Binary -> Decimal -> ASCII)")
        self.root.geometry("820x780")
        self.root.minsize(720, 640)

        self.ser = None
        self.running = False
        self.reader_thread = None
        self.q = queue.Queue()
        self.after_id = None
        self.bit_buffer = ""

        # Adaptive timing and preamble state variables (target 50ms)
        self.state = "WAITING_STARTER"  # "WAITING_STARTER" or "DECODING_DATA"
        self.bit_duration = 0.050       # 50ms per bit
        self.current_level = None
        self.pulse_start_time = 0.0
        self.pulse_samples = 0
        self.recent_alternations = []   # list of (level, duration)
        self.last_transition_time = 0.0
        self.receive_started_at = None
        self.completed_receive_durations = []
        self.timed_data_bits = 0
        self.timed_data_seconds = 0.0

        # Top settings frame
        top = ttk.LabelFrame(root, text="Connection & Configuration", padding=10)
        top.pack(fill="x", padx=10, pady=(8, 4))

        ttk.Label(top, text="Arduino COM port:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, state="readonly", width=16)
        self.port_box.grid(row=0, column=1, sticky="w")
        ttk.Button(top, text="Refresh", command=self.refresh_ports).grid(row=0, column=2, padx=6)

        ttk.Label(top, text="Bit duration (ms):").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.interval_var = tk.StringVar(value="50")
        interval_frame = ttk.Frame(top)
        interval_frame.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Entry(interval_frame, textvariable=self.interval_var, width=8).pack(side="left")
        ttk.Label(interval_frame, text="(auto-adapts from starter bits 10101010, target 50ms)", font=("Segoe UI", 9, "italic")).pack(side="left", padx=6)

        # Options frame
        options_frame = ttk.Frame(top)
        options_frame.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        self.adaptive_sync_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            options_frame, text="Sync on starter bits (10101010) & auto-adapt to 50ms",
            variable=self.adaptive_sync_var
        ).pack(anchor="w")

        self.ignore_idle_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            options_frame, text="Ignore idle bytes (00000000 and 11111111)",
            variable=self.ignore_idle_var
        ).pack(anchor="w", pady=(2, 0))

        self.invert_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options_frame, text="Invert sensor logic (Active-LOW: 0=Light ON, 1=Light OFF)",
            variable=self.invert_var
        ).pack(anchor="w", pady=(2, 0))

        # Control buttons
        buttons = ttk.Frame(root, padding=(10, 4, 10, 4))
        buttons.pack(fill="x")
        self.start_button = ttk.Button(buttons, text="Start Receiving", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(buttons, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=6)
        ttk.Button(buttons, text="Clear All", command=self.clear_output).pack(side="left", padx=2)
        ttk.Button(buttons, text="Decode All Bits", command=self.decode_all_bits).pack(side="left", padx=6)
        ttk.Button(buttons, text="Discard 1 Bit (Shift)", command=self.discard_one_bit).pack(side="left", padx=2)

        # Status and byte progress
        status_frame = ttk.Frame(root, padding=(10, 2, 10, 4))
        status_frame.pack(fill="x")
        self.status_var = tk.StringVar(value="Status: stopped")
        ttk.Label(status_frame, textvariable=self.status_var, font=("Segoe UI", 9, "bold")).pack(side="left")

        self.buffer_var = tk.StringVar(value="Current byte: [ ] (0/8 bits)")
        ttk.Label(status_frame, textvariable=self.buffer_var, font=("Consolas", 10, "bold")).pack(side="right")

        # Main tabs: preserve the existing receiver view and add timing statistics.
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        receiver_tab = ttk.Frame(self.notebook, padding=(0, 2, 0, 0))
        timing_tab = ttk.Frame(self.notebook, padding=16)
        self.notebook.add(receiver_tab, text="Receiver Output")
        self.notebook.add(timing_tab, text="Timing Statistics")

        outputs_frame = ttk.Frame(receiver_tab)
        outputs_frame.pack(fill="both", expand=True)

        # 1. Decoded ASCII Message Frame
        ascii_frame = ttk.LabelFrame(outputs_frame, text="Decoded ASCII Message (Final Output)", padding=6)
        ascii_frame.pack(fill="x", pady=(0, 4))
        self.ascii_output = tk.Text(ascii_frame, wrap="word", font=("Segoe UI", 16, "bold"), fg="#0d6efd", height=2)
        self.ascii_output.pack(fill="x")
        self.ascii_output.configure(state="disabled")

        # 2. Decoded Decimal Values Frame
        decimal_frame = ttk.LabelFrame(outputs_frame, text="Decoded Decimal Values (Base-10)", padding=6)
        decimal_frame.pack(fill="x", pady=(0, 4))
        self.decimal_output = tk.Text(decimal_frame, wrap="word", font=("Consolas", 12, "bold"), fg="#198754", height=2)
        self.decimal_output.pack(fill="x")
        self.decimal_output.configure(state="disabled")

        # 3. Step-by-Step Conversion Log Frame (Binary -> Decimal -> ASCII)
        steps_frame = ttk.LabelFrame(outputs_frame, text="Step-by-Step Decoding Log: Binary  -->  Decimal  -->  ASCII", padding=6)
        steps_frame.pack(fill="both", expand=True, pady=(0, 4))
        self.steps_output = tk.Text(steps_frame, wrap="none", font=("Consolas", 10), height=7)
        self.steps_output.pack(fill="both", expand=True)
        self.steps_output.configure(state="disabled")

        # 4. Raw Received Bits Frame
        raw_frame = ttk.LabelFrame(outputs_frame, text="Raw Received Bits (Grouped 8-bit Bytes)", padding=6)
        raw_frame.pack(fill="x")
        self.raw_output = tk.Text(raw_frame, wrap="word", font=("Consolas", 10), height=3)
        self.raw_output.pack(fill="x")
        self.raw_output.configure(state="disabled")

        timing_tab.columnconfigure(0, weight=1)
        ttk.Label(
            timing_tab,
            text="Live data reception timing",
            font=("Segoe UI", 16, "bold"),
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        ttk.Label(
            timing_tab,
            text="Timing is calculated from detected data pulses and sync events.",
            font=("Segoe UI", 10),
        ).grid(row=1, column=0, sticky="w", pady=(0, 16))

        self.average_bit_time_var = tk.StringVar(value="—")
        self.current_receive_time_var = tk.StringVar(value="Not receiving")
        self.average_receive_time_var = tk.StringVar(value="—")
        self.completed_transmissions_var = tk.StringVar(value="0")
        self.timed_bits_var = tk.StringVar(value="0")

        timing_metrics = (
            ("Average data bit time", self.average_bit_time_var, "Based on completed data pulse runs"),
            ("Current receive duration", self.current_receive_time_var, "Updates live while synchronized data is arriving"),
            ("Average receive duration", self.average_receive_time_var, "Average from sync lock to the last detected data edge"),
            ("Completed transmissions", self.completed_transmissions_var, "A transmission completes after the receiver detects idle"),
            ("Data bits included in bit-time average", self.timed_bits_var, "Count of estimated data bits timed so far"),
        )
        for row, (title, value_var, detail) in enumerate(timing_metrics, start=2):
            metric = ttk.LabelFrame(timing_tab, text=title, padding=(12, 8))
            metric.grid(row=row, column=0, sticky="ew", pady=5)
            ttk.Label(metric, textvariable=value_var, font=("Segoe UI", 18, "bold")).pack(anchor="w")
            ttk.Label(metric, text=detail, font=("Segoe UI", 9, "italic")).pack(anchor="w", pady=(2, 0))

        self.refresh_ports()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def reset_timing_statistics(self):
        """Clear timing counters for a fresh receive session."""
        self.receive_started_at = None
        self.completed_receive_durations = []
        self.timed_data_bits = 0
        self.timed_data_seconds = 0.0
        self.update_timing_display(time.perf_counter())

    def update_timing_display(self, now):
        """Refresh live and averaged receive timing values in the statistics tab."""
        if self.timed_data_bits:
            average_bit_ms = self.timed_data_seconds * 1000 / self.timed_data_bits
            self.average_bit_time_var.set(f"{average_bit_ms:.2f} ms")
        else:
            self.average_bit_time_var.set("—")

        if self.receive_started_at is not None:
            elapsed = max(0.0, now - self.receive_started_at)
            self.current_receive_time_var.set(f"{elapsed:.3f} s (receiving)")
        else:
            self.current_receive_time_var.set("Not receiving")

        if self.completed_receive_durations:
            average_receive = sum(self.completed_receive_durations) / len(self.completed_receive_durations)
            self.average_receive_time_var.set(f"{average_receive:.3f} s")
        else:
            self.average_receive_time_var.set("—")

        self.completed_transmissions_var.set(str(len(self.completed_receive_durations)))
        self.timed_bits_var.set(str(self.timed_data_bits))

    def refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self.port_box["values"] = ports
        if ports and self.port_var.get() not in ports:
            self.port_var.set(ports[0])
        elif not ports:
            self.port_var.set("")

    def decode_byte(self, byte_bits):
        """Convert an 8-bit binary string into Decimal and ASCII character."""
        dec_val = int(byte_bits, 2)
        if 32 <= dec_val <= 126:
            char_display = chr(dec_val)
        elif dec_val == 10:
            char_display = "\n"
        elif dec_val == 9:
            char_display = "\t"
        elif dec_val == 13:
            char_display = ""
        else:
            char_display = f"[{dec_val}]"
        return dec_val, char_display

    def process_bit(self, bit):
        """Append received bit to buffer and decode when 8 bits are collected."""
        self.bit_buffer += bit

        # Display raw bit
        self.raw_output.configure(state="normal")
        self.raw_output.insert("end", bit)

        # When an entire 8-bit byte is ready
        if len(self.bit_buffer) == 8:
            byte_bits = self.bit_buffer
            self.bit_buffer = ""

            # Add space between 8-bit bytes in the raw stream
            self.raw_output.insert("end", " ")

            if byte_bits == "10101010":
                # Repeating starter pattern (preamble) in continuous looping
                print(f"[SYNC] Starter bits detected (10101010) - Synchronized at 50ms")
                
                # Separate words in ASCII and Decimal displays
                self.ascii_output.configure(state="normal")
                curr_ascii = self.ascii_output.get("1.0", "end-1c").strip()
                if curr_ascii and not curr_ascii.endswith(" "):
                    self.ascii_output.insert("end", " ")
                self.ascii_output.see("end")
                self.ascii_output.configure(state="disabled")

                self.decimal_output.configure(state="normal")
                curr_dec = self.decimal_output.get("1.0", "end-1c").strip()
                if curr_dec and not curr_dec.endswith(" | "):
                    self.decimal_output.insert("end", " | ")
                self.decimal_output.see("end")
                self.decimal_output.configure(state="disabled")

                self.steps_output.configure(state="normal")
                self.steps_output.insert("end", "[SYNC: 10101010] Preamble locked (50 ms)\n")
                self.steps_output.see("end")
                self.steps_output.configure(state="disabled")
            else:
                # Check if this byte should be decoded
                is_idle = byte_bits in ("00000000", "11111111")
                if not (self.ignore_idle_var.get() and is_idle):
                    # Step 1: Decode binary to Decimal
                    # Step 2: Convert Decimal to ASCII character
                    dec_val, char_display = self.decode_byte(byte_bits)

                    # Step 3: Print explicitly to console
                    print(f"[DECODE] Binary: {byte_bits}  -->  Decimal: {dec_val:3d}  -->  ASCII: '{char_display}'")

                    # Step 4: Update GUI displays
                    # ASCII output
                    self.ascii_output.configure(state="normal")
                    self.ascii_output.insert("end", char_display)
                    self.ascii_output.see("end")
                    self.ascii_output.configure(state="disabled")

                    # Decimal output
                    self.decimal_output.configure(state="normal")
                    self.decimal_output.insert("end", f"{dec_val} ")
                    self.decimal_output.see("end")
                    self.decimal_output.configure(state="disabled")

                    # Step-by-step conversion log
                    self.steps_output.configure(state="normal")
                    self.steps_output.insert("end", f"Binary: {byte_bits}  -->  Decimal: {dec_val:3d}  -->  ASCII: '{char_display}'\n")
                    self.steps_output.see("end")
                    self.steps_output.configure(state="disabled")

        self.raw_output.see("end")
        self.raw_output.configure(state="disabled")

        # Update real-time progress indicator
        buffer_display = " ".join(self.bit_buffer)
        self.buffer_var.set(f"Current byte: [{buffer_display}] ({len(self.bit_buffer)}/8 bits)")

    def handle_sample(self, val, t):
        """Process an incoming digital sample using pulse width & edge transition timing."""
        if self.current_level is None:
            self.current_level = val
            self.pulse_start_time = t
            self.pulse_samples = 1
            self.last_transition_time = t
            return

        if val == self.current_level:
            self.pulse_samples += 1
            # When waiting for starter bits:
            # If 7 alternating pulses (1010101) were completed and current level is '0' (Bit 8 of starter):
            # Once the ongoing duration reaches >= 1.4 * 50ms (70ms), Bit 8 of starter has finished
            # and the signal is staying at '0' for Data Bit 1 (such as in 'A' = 01000001).
            if self.state == "WAITING_STARTER" and len(self.recent_alternations) == 7 and self.current_level == '0':
                ongoing_dur = t - self.pulse_start_time
                if ongoing_dur >= 1.4 * self.bit_duration:
                    self.lock_sync_from_7_pulses()
            return

        # Edge transition occurred: val != self.current_level
        duration = t - self.pulse_start_time
        completed_level = self.current_level

        # Reset tracking for new pulse
        self.current_level = val
        self.pulse_start_time = t
        self.pulse_samples = 1
        self.last_transition_time = t

        self.process_pulse(completed_level, duration, t)

    def lock_sync_from_7_pulses(self):
        """Lock sync when 7 alternating pulses (1010101) are complete and Bit 8 (0) has finished."""
        self.bit_duration = 0.050
        self.state = "DECODING_DATA"
        self.bit_buffer = ""
        self.recent_alternations = []
        self.receive_started_at = self.pulse_start_time + self.bit_duration

        self.interval_var.set("50")
        self.status_var.set("Status: SYNC locked (50 ms/bit) | Decoding data...")
        print("[SYNC] Starter bits detected (10101010) - Locked at 50ms! Decoding data...")

        self.raw_output.configure(state="normal")
        existing_text = self.raw_output.get("1.0", "end-1c").strip()
        if existing_text and not existing_text.endswith("\n"):
            self.raw_output.insert("end", "\n")
        self.raw_output.insert("end", "[SYNC:10101010 50ms] ")
        self.raw_output.see("end")
        self.raw_output.configure(state="disabled")

        self.steps_output.configure(state="normal")
        self.steps_output.insert("end", "\n=== [SYNC: 10101010] Starter Locked (50 ms) ===\n")
        self.steps_output.see("end")
        self.steps_output.configure(state="disabled")

        # Advance pulse_start_time by exactly 1 bit duration (50ms) to consume Bit 8 ('0') of the starter
        self.pulse_start_time += self.bit_duration

    def process_pulse(self, level, duration, t):
        """Classify completed pulses into starter bits (10101010) or data bits."""
        if duration < 0.010:
            return  # Filter out transient glitches shorter than 10 ms

        expected_first_bit = "1"

        if self.state == "WAITING_STARTER":
            if not self.recent_alternations:
                # The first valid pulse of starter 10101010 must be active '1' (rising from idle 0)
                if level == expected_first_bit and (0.025 <= duration <= 0.080):
                    self.recent_alternations.append((level, duration))
                return

            last_level, _ = self.recent_alternations[-1]
            if level != last_level:
                # Alternating pulse (~50ms)
                if 0.025 <= duration <= 0.080:
                    self.recent_alternations.append((level, duration))
                    # If 8 alternating pulses completed (data started with '1')
                    if len(self.recent_alternations) == 8:
                        self.trigger_sync("10101010")
                        return
                else:
                    # Longer pulse:
                    # If 7 alternating pulses (1010101) were completed and completed pulse is '0':
                    # First 50ms was Bit 8 of starter; remaining duration is Data Bit 1 ('0')!
                    if len(self.recent_alternations) == 7 and level == '0':
                        self.trigger_sync("10101010", t - duration + self.bit_duration)
                        data_dur = max(0.0, duration - self.bit_duration)
                        n_bits = self.record_data_pulse(data_dur)
                        for _ in range(n_bits):
                            self.process_bit('0')
                        return
                    elif len(self.recent_alternations) >= 4:
                        # Partial starter pattern
                        pat = "".join(l for l, _ in self.recent_alternations)
                        self.trigger_sync(pat)
                        n_bits = max(1, int(round(duration / self.bit_duration)))
                        for _ in range(n_bits):
                            self.process_bit(level)
                        return
                    else:
                        self.recent_alternations = [(level, duration)] if (level == expected_first_bit and 0.025 <= duration <= 0.080) else []
            else:
                self.recent_alternations = [(level, duration)] if (level == expected_first_bit and 0.025 <= duration <= 0.080) else []

        elif self.state == "DECODING_DATA":
            self.decode_data_pulse(level, duration)

    def trigger_sync(self, pattern, receive_started_at=None):
        """Lock timing strictly at 50ms and start data decoding."""
        self.bit_duration = 0.050
        self.state = "DECODING_DATA"
        self.bit_buffer = ""
        self.recent_alternations = []
        self.receive_started_at = receive_started_at if receive_started_at is not None else time.perf_counter()

        self.interval_var.set("50")
        self.status_var.set("Status: SYNC locked (50 ms/bit) | Decoding data...")
        print(f"[SYNC] Starter bits detected ({pattern}) - Locked at 50ms! Decoding data...")

        # Display starter sync marker in raw box
        self.raw_output.configure(state="normal")
        existing_text = self.raw_output.get("1.0", "end-1c").strip()
        if existing_text and not existing_text.endswith("\n"):
            self.raw_output.insert("end", "\n")
        self.raw_output.insert("end", f"[SYNC:{pattern} 50ms] ")
        self.raw_output.see("end")
        self.raw_output.configure(state="disabled")

        self.steps_output.configure(state="normal")
        self.steps_output.insert("end", f"\n=== [SYNC: {pattern}] Starter Locked (50 ms) ===\n")
        self.steps_output.see("end")
        self.steps_output.configure(state="disabled")

    def decode_data_pulse(self, level, duration):
        """Convert a pulse of specific duration into the exact number of 50ms data bits."""
        n_bits = self.record_data_pulse(duration)
        for _ in range(n_bits):
            self.process_bit(level)

    def record_data_pulse(self, duration):
        """Accumulate pulse duration and estimated bits for the live bit-time average."""
        n_bits = max(1, int(round(duration / self.bit_duration)))
        self.timed_data_seconds += duration
        self.timed_data_bits += n_bits
        return n_bits

    def check_idle(self, now):
        """Detect when transmission finishes, flush trailing bits if needed, and reset to waiting for starter bits."""
        if self.state == "DECODING_DATA":
            idle_time = now - self.last_transition_time
            if idle_time > 0.35: # 350ms idle
                if self.receive_started_at is not None:
                    receive_duration = max(0.0, self.last_transition_time - self.receive_started_at)
                    self.completed_receive_durations.append(receive_duration)
                    self.receive_started_at = None

                # If a byte is waiting on trailing '0's (like 'D' = 01000100), flush them
                needed = (8 - (len(self.bit_buffer) % 8)) % 8
                if 0 < needed <= 4 and self.current_level == '0':
                    for _ in range(needed):
                        self.process_bit('0')

                self.state = "WAITING_STARTER"
                self.bit_buffer = ""
                self.recent_alternations = []
                self.status_var.set("Status: listening... (locked: 50 ms) waiting for starter bits (10101010)")
                self.buffer_var.set("Current byte: [ ] (0/8 bits)")
                
                curr_msg = self.ascii_output.get("1.0", "end-1c").strip()
                if curr_msg:
                    print(f"[COMPLETE] Transmission Idle - Decoded Message: '{curr_msg}'")

            self.update_timing_display(now)

    def decode_all_bits(self):
        """Re-scan all raw bits currently in the output box and decode them."""
        import re
        content = self.raw_output.get("1.0", "end-1c")
        clean_text = re.sub(r'\[.*?\]', '', content)

        # First extract full 8-bit whitespace-separated tokens
        tokens = [w for w in clean_text.split() if len(w) == 8 and all(c in '01' for c in w)]
        if not tokens:
            # Fallback for unspaced raw bit stream
            raw_bits = "".join(c for c in clean_text if c in ("0", "1"))
            tokens = [raw_bits[i:i+8] for i in range(0, len(raw_bits) - len(raw_bits) % 8, 8)]

        if not tokens:
            return

        ascii_result = []
        decimal_result = []
        steps_result = []

        print("\n--- Manual Re-Decode of All Bits ---")
        for chunk in tokens:
            if chunk == "10101010":
                ascii_result.append(" ")
                decimal_result.append("|")
                steps_result.append("[SYNC: 10101010] Starter Bits")
                continue
            if self.ignore_idle_var.get() and chunk in ("00000000", "11111111"):
                continue

            dec_val, char_display = self.decode_byte(chunk)
            print(f"[RE-DECODE] Binary: {chunk}  -->  Decimal: {dec_val:3d}  -->  ASCII: '{char_display}'")
            ascii_result.append(char_display)
            decimal_result.append(str(dec_val))
            steps_result.append(f"Binary: {chunk}  -->  Decimal: {dec_val:3d}  -->  ASCII: '{char_display}'")

        self.ascii_output.configure(state="normal")
        self.ascii_output.delete("1.0", "end")
        self.ascii_output.insert("end", "".join(ascii_result).strip())
        self.ascii_output.see("end")
        self.ascii_output.configure(state="disabled")

        self.decimal_output.configure(state="normal")
        self.decimal_output.delete("1.0", "end")
        self.decimal_output.insert("end", " ".join(decimal_result))
        self.decimal_output.see("end")
        self.decimal_output.configure(state="disabled")

        self.steps_output.configure(state="normal")
        self.steps_output.delete("1.0", "end")
        self.steps_output.insert("end", "\n".join(steps_result) + "\n")
        self.steps_output.see("end")
        self.steps_output.configure(state="disabled")

    def discard_one_bit(self):
        """Shift alignment by discarding 1 bit if transmission began mid-byte."""
        if self.bit_buffer:
            self.bit_buffer = self.bit_buffer[1:]
        else:
            content = self.raw_output.get("1.0", "end-1c").rstrip()
            if content:
                content = content[:-1].rstrip()
                self.raw_output.configure(state="normal")
                self.raw_output.delete("1.0", "end")
                self.raw_output.insert("end", content + (" " if content else ""))
                self.raw_output.configure(state="disabled")

        buffer_display = " ".join(self.bit_buffer)
        self.buffer_var.set(f"Current byte: [{buffer_display}] ({len(self.bit_buffer)}/8 bits)")

    def start(self):
        port = self.port_var.get().strip()
        if not port:
            messagebox.showerror("No COM port", "Select the Arduino COM port first.")
            return
        try:
            interval = int(self.interval_var.get())
            if interval < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid interval", "Enter a bit duration of at least 1 millisecond.")
            return

        try:
            self.ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
            time.sleep(2)  # Arduino may reset when serial port opens.
            self.ser.reset_input_buffer()
        except Exception as exc:
            messagebox.showerror("Serial connection error", f"Could not open {port}.\n\n{exc}\n\nClose Arduino Serial Monitor and try again.")
            self.ser = None
            return

        # Reset decoder state
        self.running = True
        self.bit_duration = 0.050
        self.state = "WAITING_STARTER"
        self.current_level = None
        self.pulse_start_time = 0.0
        self.pulse_samples = 0
        self.recent_alternations = []
        self.bit_buffer = ""
        self.last_transition_time = time.perf_counter()
        self.reset_timing_statistics()

        # Clear any stale queue items
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

        self.buffer_var.set("Current byte: [ ] (0/8 bits)")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status_var.set(f"Status: listening on {port}... waiting for starter bits (10101010)")

        self.reader_thread = threading.Thread(target=self.read_serial, daemon=True)
        self.reader_thread.start()
        self.poll_queue()

    def read_serial(self):
        """Background thread reading Arduino serial lines and placing samples with timestamps into queue."""
        while self.running and self.ser:
            try:
                line = self.ser.readline().decode("utf-8", errors="ignore").strip()
                if line in ("0", "1"):
                    t = time.perf_counter()
                    bit_val = line
                    if self.invert_var.get():
                        bit_val = "0" if bit_val == "1" else "1"
                    self.q.put((bit_val, t))
            except (serial.SerialException, OSError):
                break

    def poll_queue(self):
        """Main Tkinter thread polling the queue and updating UI safely."""
        if not self.running:
            return

        try:
            while True:
                bit_val, t = self.q.get_nowait()
                if self.adaptive_sync_var.get():
                    self.handle_sample(bit_val, t)
                else:
                    self.process_bit(bit_val)
        except queue.Empty:
            pass

        if self.adaptive_sync_var.get():
            self.check_idle(time.perf_counter())

        self.after_id = self.root.after(15, self.poll_queue)

    def stop(self):
        if self.receive_started_at is not None:
            stopped_at = time.perf_counter()
            self.completed_receive_durations.append(max(0.0, stopped_at - self.receive_started_at))
            self.receive_started_at = None
            self.update_timing_display(stopped_at)

        self.running = False
        if self.after_id is not None:
            self.root.after_cancel(self.after_id)
            self.after_id = None
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.status_var.set("Status: stopped")

    def clear_output(self):
        self.bit_buffer = ""
        self.state = "WAITING_STARTER"
        self.recent_alternations = []
        self.current_level = None
        self.reset_timing_statistics()

        self.raw_output.configure(state="normal")
        self.raw_output.delete("1.0", "end")
        self.raw_output.configure(state="disabled")

        self.ascii_output.configure(state="normal")
        self.ascii_output.delete("1.0", "end")
        self.ascii_output.configure(state="disabled")

        self.decimal_output.configure(state="normal")
        self.decimal_output.delete("1.0", "end")
        self.decimal_output.configure(state="disabled")

        self.steps_output.configure(state="normal")
        self.steps_output.delete("1.0", "end")
        self.steps_output.configure(state="disabled")

        self.buffer_var.set("Current byte: [ ] (0/8 bits)")
        if self.running:
            self.status_var.set("Status: listening... waiting for starter bits (10101010)")

    def on_close(self):
        self.stop()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = LiFiReceiverApp(root)
    root.mainloop()
