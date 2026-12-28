#!/usr/bin/env python3
#Please Note - This tool was "vibe-coded" using Claude Opus 5.6

"""Convert between SCELBI-8H/8B FSK cassette audio, Intel HEX, binary, and MEA or SCELBAL text.

    python SCELBI_FSK.py program.hex            -> program.wav  (load with R or 077 370)
    python SCELBI_FSK.py program.bin            -> program.wav  (starts at 000 000)
    python SCELBI_FSK.py source.txt             -> source.wav   (load with MEA's E command)
    python SCELBI_FSK.py program.bas            -> program.wav  (load with SCELBAL's LOAD)
    python SCELBI_FSK.py tape.wav               -> tape.txt if the tape holds text (from MEA's
                                                    W or SCELBAL's SAVE), otherwise tape.hex
    python SCELBI_FSK.py tape.wav program.bas   -> a SCELBAL program from SAVE
    python SCELBI_FSK.py tape.wav program.bin   -> any other type, by naming the output

The file extensions choose the conversion: .wav, .hex, .bin, or a text file:
.asm/.src for MEA, .bas/.sbl for SCELBAL, or .txt for either.  Any type converts
to any other.  Existing files are only replaced with --force.

MEA's assembler and SCELBAL need upper case, so .asm, .src, .bas and .sbl files
are converted to upper case when read.  Use --keep-case to prevent that, or
--upper to do it to a .txt.

SCELBAL's LOAD and SAVE need the tape patch for SCELBAL.  LOAD replaces the
program in memory.  Blank lines in .bas and .sbl files are left out, because a
line without a line number makes SCELBAL stop.

Uses the format read by SCELBI's standard page-77 tape PROM (also part of
MEA).  Needs only the Python standard library.

Format:
  bit        1.536 ms; 0 = 2 cycles of 1302 Hz, 1 = 4 cycles of 2604 Hz
  frame      start bit (1), 4 data bits LSB first, then idle (0)
  character  two frames, low nibble first
  byte       two characters:  P H L T d7 d6 d5 d4   P 0 0 0 d3 d2 d1 d0
             (P = even parity; H/L = page/low address; T = trailer)
  file       leader (idle tone), then H, L, data... per block, then trailer

Text (MEA's E and W, SCELBAL's LOAD and SAVE), addressed to 010 000 octal:
  4 bytes    end-of-text pointer (low, page), line count (low, high)
  lines      7-bit ASCII with the top bit set, each followed by a zero byte
"""
import argparse
import math
import os
import sys
import wave
from array import array
from fractions import Fraction
from functools import lru_cache
from itertools import accumulate, chain, cycle
from operator import mul, sub

# The write board divides the CPU's 250 kHz SYNC signal to make its tones:
# /192 = 1302.08 Hz for a 0, /96 = 2604.17 Hz for a 1, and /384 for the bit rate.
BIT_TIME = Fraction(384, 250_000)
CYCLES = (2, 4)                         # tone cycles per 0 bit and per 1 bit
ST_DATA, ST_TRAILER, ST_LOW, ST_HIGH = 0o000, 0o020, 0o040, 0o100
ADDRESS_LIMIT = 0x4000                  # the 8008 has 14 address bits


TEXT_START, TEXT_LIMIT = 0x0800, 0x3000 # MEA text buffer: 010 000 up to its PROMs
LINE_MAX = 72

SCELBAL_LINE_MAX = 79                   # SCELBAL's line input buffer
SCELBAL_TEXT_MAX = 0x10FF               # what LOAD can fit in 033 001 - 053 377

ASSEMBLY_TYPES = (".asm", ".src")
SCELBAL_TYPES = (".bas", ".sbl")
SOURCE_TYPES = ASSEMBLY_TYPES + SCELBAL_TYPES   # upper case unless --keep-case
TEXT_TYPES = (".txt",) + SOURCE_TYPES
HEX_TYPES = (".hex", ".ihx", ".ihex")
HELP_WORDS = ("help", "-help", "--help", "-h", "/?")


class ConvertError(Exception):
    pass


# ---------------------------------------------------------------- Intel HEX


def read_hex(path):
    """Return {address: byte}.  Any damage in the file is an error."""
    memory = {}
    base = 0
    ended = False
    with open(path, encoding="ascii", errors="replace") as f:
        for number, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue

            def bad(why):
                return ConvertError(f"{path}, line {number}: {why}")

            if ended:
                raise bad("data after the end-of-file record")
            if line[0] != ":":
                raise bad("does not start with ':'")
            if len(line) % 2 == 0:
                raise bad("odd number of hex digits (one missing or extra)")
            try:
                record = bytes.fromhex(line[1:])
            except ValueError:
                raise bad("contains something that is not a hex digit") from None
            if len(record) < 5 or len(record) != record[0] + 5:
                raise bad("length does not match the record's byte count")
            if sum(record) & 0xFF:
                raise bad("checksum is wrong")

            kind, data = record[3], record[4:-1]
            if kind == 0:
                start = base + (record[1] << 8 | record[2])
                for address, value in enumerate(data, start):
                    if address >= ADDRESS_LIMIT:
                        raise bad(f"address {address:#06x} is beyond the 8008's 16K")
                    if memory.get(address, value) != value:
                        raise bad(f"address {address:#06x} was already given a different value")
                    memory[address] = value
            elif kind == 1:
                ended = True
            elif kind in (2, 4):
                if len(data) != 2:
                    raise bad("extended address record must hold 2 bytes")
                base = int.from_bytes(data, "big") << (4 if kind == 2 else 16)
            elif kind not in (3, 5):    # 3 and 5 give a start address: ignored
                raise bad(f"unknown record type {kind:02X}")
    if not ended:
        raise ConvertError(f"{path}: no end-of-file record; the file may be cut short")
    if not memory:
        raise ConvertError(f"{path}: contains no data")
    return memory


def write_hex(path, memory):
    lines = []
    for start, data in find_blocks(memory):
        for i in range(0, len(data), 16):
            chunk = data[i:i + 16]
            record = bytes([len(chunk), start + i >> 8, start + i & 0xFF, 0]) + chunk
            lines.append(f":{record.hex().upper()}{-sum(record) & 0xFF:02X}\n")
    lines.append(":00000001FF\n")
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.writelines(lines)


def find_blocks(memory):
    """Split memory into [(start, bytes)] runs of consecutive addresses."""
    blocks = []
    for address in sorted(memory):
        if blocks and address == blocks[-1][0] + len(blocks[-1][1]):
            blocks[-1][1].append(memory[address])
        else:
            blocks.append((address, bytearray([memory[address]])))
    return blocks


# ------------------------------------------------------------------- binary

def read_bin(path, start):
    with open(path, "rb") as f:
        data = f.read(ADDRESS_LIMIT + 1)
    if not data:
        raise ConvertError(f"{path}: is empty")
    if start + len(data) > ADDRESS_LIMIT:
        raise ConvertError(f"{path}: does not fit in the 8008's 16K from {octal(start)}")
    return dict(enumerate(data, start))


def write_bin(path, memory, start):
    """Write memory from start onwards; return how many filler bytes were added."""
    if min(memory) < start:
        raise ConvertError(f"there is data at {octal(min(memory))}, below the --start address")
    data = bytes(memory.get(address, 0) for address in range(start, max(memory) + 1))
    with open(path, "wb") as f:
        f.write(data)
    return len(data) - len(memory)


# ------------------------------------------------- MEA and SCELBAL text tapes

def read_text(path, upper=None):
    """Return memory holding the text as MEA's W or SCELBAL's SAVE would write it.

    upper is True or False, or None to let the file extension decide.
    """
    extension = os.path.splitext(path)[1].lower()
    scelbal = extension in SCELBAL_TYPES
    user = "SCELBAL" if scelbal else "MEA's assembler"
    line_max = SCELBAL_LINE_MAX if scelbal else LINE_MAX
    automatic = upper is None
    if automatic:
        upper = extension in SOURCE_TYPES
    with open(path, encoding="utf-8-sig") as f:
        try:
            lines = f.read().split("\n")
        except UnicodeDecodeError:
            raise ConvertError(f"{path}: is not a text file") from None
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise ConvertError(f"{path}: contains no text")

    text = bytearray()
    lowercase = converted = count = 0
    unnumbered = []
    for number, line in enumerate(lines, 1):
        line = line.expandtabs().rstrip()
        if scelbal:
            if not line:
                continue
            if not "0" <= line.lstrip()[0] <= "9":
                unnumbered.append(number)
        count += 1
        line = line or " "              # MEA stores a blank line as a space
        if upper:
            converted += line != line.upper()
            line = line.upper()
        lowercase += line != line.upper()
        for character in line:
            if not " " <= character <= "~":
                raise ConvertError(f"{path}, line {number}: {character!r} is not plain ASCII")
        if len(line) > line_max:
            raise ConvertError(f"{path}, line {number}: {len(line)} characters; "
                               f"{'SCELBAL' if scelbal else 'MEA'} allows {line_max}")
        text += bytes(ord(character) | 0x80 for character in line) + b"\0"
    if converted and automatic:
        print(f"note: converted {converted} line(s) to upper case for {user}; "
              "use --keep-case to prevent this")
    if lowercase:
        print(f"warning: {lowercase} line(s) contain lower case, which {user} may "
              "not accept; use --upper to convert", file=sys.stderr)
    if unnumbered:
        print(f"warning: {len(unnumbered)} line(s) have no line number, starting with line "
              f"{unnumbered[0]} of the file; SCELBAL stops at such a line", file=sys.stderr)

    end = TEXT_START + 4 + len(text)
    if end >= TEXT_LIMIT:
        raise ConvertError(f"{path}: too long; at most {TEXT_LIMIT - TEXT_START - 5} bytes fit")
    if scelbal and len(text) > SCELBAL_TEXT_MAX:
        raise ConvertError(f"{path}: too long for SCELBAL; it needs {len(text)} bytes and "
                           f"{SCELBAL_TEXT_MAX} fit")
    header = bytes([end & 0xFF, end >> 8, count & 0xFF, count >> 8])
    return dict(enumerate(header + text + b"\0", TEXT_START))  # W also saves the byte at end


def workspace_lines(memory):
    """Return (lines, problems), or None if memory is not an MEA or SCELBAL text."""
    if min(memory) != TEXT_START or not all(TEXT_START + i in memory for i in range(5)):
        return None
    end = memory[TEXT_START] | memory[TEXT_START + 1] << 8
    count = memory[TEXT_START + 2] | memory[TEXT_START + 3] << 8
    if not TEXT_START + 4 <= end < TEXT_LIMIT or not max(memory) <= end:
        return None
    problems = []
    data = bytes(memory.get(a, 0xBF) for a in range(TEXT_START + 4, end))   # 0xBF = "?"
    if max(memory) < end - 1:
        problems.append("the tape ended before all of the text was read")
    if data and data[-1]:
        problems.append("the last line is incomplete")
        data += b"\0"
    lines = []
    for raw in data.split(b"\0")[:-1]:
        line = "".join(chr(value & 0x7F) for value in raw)
        if not line.isprintable():
            problems.append(f"line {len(lines) + 1} contains control characters, shown as ?")
            line = "".join(c if c.isprintable() else "?" for c in line)
        lines.append("" if line == " " else line)
    if len(lines) != count:
        problems.append(f"the header says {count} lines but {len(lines)} were found")
    return lines, problems


# ------------------------------------------------------------- tape: writing

def character_nibbles(value):
    if bin(value).count("1") % 2:
        value |= 0o200                  # make parity even
    return value & 0x0F, value >> 4


def byte_nibbles(status, value):
    return character_nibbles(status | value >> 4) + character_nibbles(value & 0x0F)


def tape_nibbles(blocks):
    for start, data in blocks:
        yield from byte_nibbles(ST_HIGH, start >> 8)
        yield from byte_nibbles(ST_LOW, start & 0xFF)
        for value in data:
            yield from byte_nibbles(ST_DATA, value)
    yield from byte_nibbles(ST_TRAILER, blocks[-1][1][-1])  # value is ignored


def tape_bits(blocks, leader_bits, gap_bits, tail_bits):
    yield from (0 for _ in range(leader_bits))
    for nibble in tape_nibbles(blocks):
        yield 1
        for i in range(4):
            yield nibble >> i & 1
        yield from (0 for _ in range(gap_bits))
    yield from (0 for _ in range(tail_bits))


class Modulator:
    """Turns bits into samples without rounding drift.

    A bit is rarely a whole number of samples, so each one starts at its exact
    fractional position.  The positions repeat, which makes caching effective.
    """

    def __init__(self, rate, amplitude, square, bit_time=BIT_TIME):
        self.samples_per_bit = bit_time * rate
        self.position = Fraction(0)     # start of the next bit, past the last sample
        self.peak = amplitude * 32767
        self.square = square
        self.render = lru_cache(maxsize=None)(self._render)

    def _render(self, bit, offset):
        end = offset + self.samples_per_bit
        step = 2 * math.pi * CYCLES[bit] / float(self.samples_per_bit)
        samples = array("h")
        for i in range(math.ceil(offset), math.ceil(end)):
            level = math.sin(step * float(i - offset))
            if self.square:
                level = 1.0 if level >= 0 else -1.0
            samples.append(round(self.peak * level))
        if sys.byteorder == "big":
            samples.byteswap()
        return samples.tobytes(), end - math.ceil(end) + 1

    def encode(self, bit):
        data, following = self.render(bit, self.position)
        self.position = following
        return data


def write_wav(path, memory, args):
    """Write a tape; return its length in seconds."""
    bit_time = CYCLES[0] / Fraction(round(args.tone * 100), 100) if args.tone else BIT_TIME
    modulator = Modulator(args.rate, args.volume, args.square, bit_time)
    bits = tape_bits(find_blocks(memory), round(args.leader / bit_time), args.gap,
                     round(1 / bit_time))
    audio = b"".join(map(modulator.encode, bits))
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(args.rate)
        out.writeframes(audio)
    return len(audio) / 2 / args.rate


# ------------------------------------------------------------- tape: reading

SPB = 16        # the signal is resampled to 16 samples per bit: 8 or 4 per tone cycle


def load_audio(path):
    """Return (samples, rate) for the loudest channel, reduced to 16 bits."""
    try:
        with wave.open(path, "rb") as f:
            channels, width, rate = f.getnchannels(), f.getsampwidth(), f.getframerate()
            data = f.readframes(f.getnframes())
    except (wave.Error, EOFError) as error:
        raise ConvertError(f"{path}: cannot read this WAV ({error}); "
                           "save it as 16-bit PCM and try again") from None
    if width == 1:
        wide = bytearray(2 * len(data))
        wide[1::2] = data.translate(bytes(i ^ 0x80 for i in range(256)))
        data = bytes(wide)
    elif width > 2:
        usable = len(data) // width * width
        wide = bytearray(usable // width * 2)
        wide[0::2] = data[width - 2:usable:width]
        wide[1::2] = data[width - 1:usable:width]
        data = bytes(wide)
    samples = array("h", data[:len(data) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if channels > 1:
        samples = max((samples[i::channels] for i in range(channels)),
                      key=lambda channel: sum(map(abs, channel[::101])))
    if len(samples) < rate // 2:
        raise ConvertError(f"{path}: too short to hold a tape file")
    return samples, rate


def measure_bit(samples, rate):
    """Return the length of a bit in samples, from the pitch of the idle tone.

    This allows for a recorder that runs fast or slow.
    """
    nominal = float(BIT_TIME * rate) / 4            # half a cycle of the 0 tone
    low, high = nominal * 0.77, nominal * 1.3
    half = max(1, round(nominal * 2))
    level = max(map(abs, samples[::7])) * 0.1
    found = []
    # Look at pieces spread over the recording; stop when there is plenty of tone.
    size, pieces = int(rate * 0.25), 60
    span = max(1, (len(samples) - size) // pieces)
    for start in range(0, len(samples) - size + 1, span):
        piece = samples[start:start + size]
        total = array("d", accumulate(chain((0,), piece)))
        previous, sign = None, 0
        for i in range(half, size - half):
            value = piece[i] - (total[i + half] - total[i - half]) / (2 * half)
            if abs(value) > level and (value > 0) != (sign > 0):
                if sign and previous is not None and low < i - previous < high:
                    found.append(i - previous)
                previous, sign = i, (1 if value > 0 else -1)
    if len(found) < 200:
        raise ConvertError("no SCELBI idle tone (about 1300 Hz) found in this recording")
    middle = sorted(found)[len(found) // 2]
    close = [x for x in found if abs(x - middle) <= max(1.5, middle * 0.06)]
    return 4 * sum(close) / len(close)


def detect_tones(samples, bit_length):
    """Return (tone, power), SPB values per bit.

    tone runs from -1 (all 0 tone) to +1 (all 1 tone), each value measured over
    one bit time centred on that point.
    """
    # Resample by averaging: differences of a running total at exact positions.
    total = array("d", accumulate(chain((0,), samples)))
    step = bit_length / SPB
    count = int((len(samples) - 1) / step)
    at = array("d", (total[int(p)] + (p - int(p)) * samples[int(p)]
                     for p in (i * step for i in range(count + 1))))
    del total
    x = array("d", map(sub, at[1:], at))
    # A square root of 1/2 makes both references equally strong on the 8-step cycle.
    h = math.sqrt(0.5)
    references = (((1, h, 0, -h, -1, -h, 0, h), (0, h, 1, h, 0, -h, -1, -h)),   # 0 tone
                  ((1, 0, -1, 0), (0, 1, 0, -1)))                               # 1 tone
    powers = []
    for pair in references:
        parts = []
        for reference in pair:
            running = array("d", accumulate(chain((0.0,), map(mul, x, cycle(reference)))))
            parts.append(array("d", map(sub, running[SPB:], running)))
        powers.append(array("d", (a * a + b * b for a, b in zip(*parts))))
    zero, one = powers
    pad = [0.0] * (SPB // 2)
    tone = array("d", pad)
    tone.extend((b - a) / (a + b) if a + b else 0.0 for a, b in zip(zero, one))
    power = array("d", pad)
    power.extend(map(float.__add__, zero, one))
    tone.extend(pad)
    power.extend(pad)
    return tone, power


class TapeReader:
    """Finds frames, characters and files in the detected tones."""

    LEADER_BITS = 48        # steady 0 tone required before a file

    def __init__(self, tone, power, seconds_per_bit):
        self.tone, self.power = tone, power
        self.seconds = seconds_per_bit / SPB
        ordered = sorted(power[::SPB])
        self.floor = ordered[len(ordered) * 3 // 4] * 0.01      # 10% of the usual level
        self.end = len(tone) - 8 * SPB

    def time(self, position):
        seconds = position * self.seconds
        return f"{int(seconds) // 60}:{seconds % 60:06.3f}"

    def frame(self, position, leader=False):
        """Return (start, next position, [4 bit strengths]) or None if the signal ends."""
        tone, power = self.tone, self.power
        quiet = idle = 0
        while position < self.end:
            if power[position] < self.floor:
                quiet += 1
                idle = 0
                if quiet > 64 * SPB and not leader:
                    return None
            else:
                quiet = 0
                if tone[position] < 0:
                    idle += 1
                else:
                    # A start bit begins here if its middle, half a bit on, is a 1.
                    # Try nearby positions, as noise can move the edge a little.
                    best = max(range(max(position - SPB // 2, SPB), position + SPB // 2),
                               key=lambda p: tone[p + SPB // 2] - tone[p - SPB // 2]
                               - tone[p + 11 * SPB // 2]
                               + sum(abs(tone[p + SPB // 2 + k * SPB]) for k in range(1, 5)))
                    centre = best + SPB // 2
                    ready = idle >= self.LEADER_BITS * SPB or not leader
                    if ready and tone[centre] > 0.3 and tone[centre + 5 * SPB] < 0:
                        return best, centre + 5 * SPB, [tone[centre + k * SPB] for k in range(1, 5)]
                    idle = 0
            position += 1
        return None

    def character(self, position, leader=False):
        """Return (start, next position, value, repaired) or None."""
        first = self.frame(position, leader)
        second = first and self.frame(first[1])
        if not second:
            return None
        strengths = first[2] + second[2]
        value = sum((s > 0) << i for i, s in enumerate(strengths))
        repaired = bin(value).count("1") % 2 == 1
        if repaired:                    # assume the least certain bit is the wrong one
            value ^= 1 << min(range(8), key=lambda i: abs(strengths[i]))
        return first[0], second[1], value, repaired

    def files(self):
        """Yield (time, memory, problems) for each file on the tape."""
        position = SPB
        while True:
            start = self.character(position, leader=True)
            if not start:
                return
            if start[3] or start[2] & 0o160 != ST_HIGH:
                position = start[0] + SPB       # noise, not the start of a file
                continue
            memory, problems, position = self.file(start[0])
            if memory:
                yield self.time(start[0]), memory, problems

    def file(self, position):
        memory, problems = {}, []
        high = low = None
        while True:
            first = self.character(position)
            second = first and self.character(first[1])
            if not second:
                problems.append("the signal ended before the end-of-file marker")
                return memory, problems, first[1] if first else self.end
            when = self.time(first[0])
            status = first[2] & 0o160
            if status not in (ST_DATA, ST_TRAILER, ST_LOW, ST_HIGH) or second[2] & 0o160:
                problems.append(f"at {when}: lost track of the data; the rest of this file "
                                "was not read")
                return memory, problems, first[1]
            position = second[1]
            value = (first[2] & 0x0F) << 4 | second[2] & 0x0F
            repaired = first[3] or second[3]
            if status == ST_TRAILER:
                return memory, problems, position
            if status == ST_HIGH:
                high, low = value & 0x3F, 0 if low is None else low
                what = "a page address"
            elif status == ST_LOW:
                low = value
                what = "a low address"
            else:
                address = high << 8 | low
                memory[address] = value
                what = f"the byte at {octal(address)}"
                high, low = (address + 1 >> 8) & 0x3F, address + 1 & 0xFF
            if repaired:
                problems.append(f"at {when}: parity error in {what}; "
                                f"{value:03o} is a best guess")


def read_wav(path):
    samples, rate = load_audio(path)
    bit_length = measure_bit(samples, rate)
    speed = float(BIT_TIME * rate) / bit_length
    tone, power = detect_tones(samples, bit_length)
    files = list(TapeReader(tone, power, bit_length / rate).files())
    if not files:
        raise ConvertError(f"{path}: found the idle tone but no readable tape file")
    print(f"{path}: {len(files)} file(s), tape speed {speed:.1%} of normal")
    return files


# ------------------------------------------------------------------- program

def octal(address):
    return f"{address >> 8:03o} {address & 0xFF:03o}"


def number(low, high):
    def check(text):
        value = float(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value
    return check


def file_kind(path):
    extension = os.path.splitext(path)[1].lower()
    if extension == ".wav":
        return "wav"
    if extension in HEX_TYPES:
        return "hex"
    if extension == ".bin":
        return "bin"
    if extension in TEXT_TYPES:
        return "text"
    raise ConvertError(f"{path}: unknown file type; use .wav, .hex, .bin, or one of "
                       + ", ".join(TEXT_TYPES))


def describe(memory):
    for start, data in find_blocks(memory):
        print(f"  {octal(start)} - {octal(start + len(data) - 1)}   ({len(data)} bytes)")


def save(path, kind, memory, args):
    """Write one output file; return any problems found on the way."""
    if kind == "wav":
        seconds = int(write_wav(path, memory, args))
        print(f"{path}: {len(memory)} bytes, {seconds // 60}:{seconds % 60:02d}")
        describe(memory)
        workspace = workspace_lines(memory)
        if workspace:
            extension = os.path.splitext(args.source)[1].lower()
            if extension in SCELBAL_TYPES:
                print("note: this is a SCELBAL program. In SCELBAL, type LOAD to load it "
                      "(needs the tape patch).")
            elif extension in ASSEMBLY_TYPES:
                print("note: this is an MEA editor workspace. In MEA, type K then E to load it.")
            else:
                print("note: this is text. In MEA, type K then E to load it; in SCELBAL, type "
                      "LOAD.")
        elif any(address >= 0x3000 for address in memory):
            print("note: some of this loads at page 060 or above, where the MEA and tape "
                  "PROMs live.")
        if any(0o070 <= address <= 0o377 for address in memory):
            print("note: this overwrites page 0 RAM that MEA uses. Load it with the standalone\n"
                  "      routine at 077 370, not with MEA's R command, and do not return to MEA\n"
                  "      before running it.")
        return []
    if kind == "hex":
        write_hex(path, memory)
        print(f"{path}: {len(memory)} bytes")
        describe(memory)
        if workspace_lines(memory):
            print("note: this looks like text from MEA's editor or SCELBAL. Give an output name "
                  "ending in\n      .txt or .bas to get it as text.")
        return []
    if kind == "bin":
        filler = write_bin(path, memory, args.start)
        print(f"{path}: {len(memory) + filler} bytes, starting at {octal(args.start)}")
        describe(memory)
        if filler:
            print(f"note: {filler} bytes that were not in the input are filled with 000.")
            if args.start < min(memory):
                print(f"      To leave out the ones at the front, use --start "
                      f"{min(memory) >> 8:03o}{min(memory) & 0xFF:03o}")
        return []
    workspace = workspace_lines(memory)
    if workspace is None:
        raise ConvertError("this is not text from MEA's editor or SCELBAL, so it cannot be saved "
                           "as text; use a .hex or .bin output instead")
    lines, problems = workspace
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.writelines(line + "\n" for line in lines)
    print(f"{path}: {len(lines)} lines of text")
    return problems


def output_paths(args, files, source_kind):
    """Choose an output path for each file."""
    paths = []
    for i, (_, memory, _) in enumerate(files, 1):
        if args.target:
            stem, extension = os.path.splitext(args.target)
        else:
            stem = os.path.splitext(args.source)[0]
            if source_kind != "wav":
                extension = ".wav"
            else:
                extension = ".txt" if workspace_lines(memory) else ".hex"
        # A tape can hold several files; number the outputs if so.
        paths.append(stem + (f"_{i}" if len(files) > 1 else "") + extension)
    return paths


def convert(args):
    source_kind = file_kind(args.source)
    if args.target:
        file_kind(args.target)          # reject an unknown type before doing any work
    if source_kind == "wav":
        files = read_wav(args.source)
    elif source_kind == "hex":
        files = [("", read_hex(args.source), [])]
    elif source_kind == "bin":
        files = [("", read_bin(args.source, args.start), [])]
    else:
        files = [("", read_text(args.source, args.upper), [])]

    targets = output_paths(args, files, source_kind)
    for path in targets:
        if os.path.abspath(path) == os.path.abspath(args.source):
            raise ConvertError("the output would overwrite the input file")
        if os.path.exists(path) and not args.force:
            raise ConvertError(f"{path} already exists; choose another name or add --force")

    failed = False
    for path, (when, memory, problems) in zip(targets, files):
        if when:
            print(f"file starting at {when}:")
        try:
            problems = problems + save(path, file_kind(path), memory, args)
        except ConvertError as error:
            if len(files) == 1:
                raise
            problems = problems + [str(error)]
        for problem in problems[:20]:
            print(f"warning: {problem}", file=sys.stderr)
        if len(problems) > 20:
            print(f"warning: ... and {len(problems) - 20} more", file=sys.stderr)
        failed = failed or bool(problems)
    return 1 if failed else 0


def octal_address(text):
    """Accept 054000 or "054 000": three octal digits of page, three of location."""
    digits = text.replace(" ", "")
    if len(digits) != 6 or set(digits) - set("01234567") or \
            int(digits[:3], 8) > 0o77 or int(digits[3:], 8) > 0o377:
        raise argparse.ArgumentTypeError("must be a page and location in octal, such as 054000")
    return int(digits[:3], 8) << 8 | int(digits[3:], 8)


def main():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__.split("Uses the format")[0])
    parser.add_argument("source", help="input: .wav, .hex, .bin, or .txt/.asm/.src/.bas/.sbl")
    parser.add_argument("target", nargs="?",
                        help="output; if left out, chosen as shown above")
    parser.add_argument("--force", action="store_true", help="replace existing output files")
    case = parser.add_mutually_exclusive_group()
    case.add_argument("--upper", dest="upper", action="store_true", default=None,
                      help="convert text to upper case (default for all text but .txt)")
    case.add_argument("--keep-case", dest="upper", action="store_false", default=None,
                      help="leave upper and lower case as they are (default for .txt)")
    parser.add_argument("--start", type=octal_address, default=0, metavar="PPPLLL",
                        help="octal address of the first byte in a .bin file (default 000000)")
    audio = parser.add_argument_group("when writing a .wav")
    audio.add_argument("--leader", type=number(1, 120), default=5.0, metavar="SEC",
                       help="leader tone length (default 5)")
    audio.add_argument("--gap", type=int, choices=range(2, 21), default=3, metavar="BITS",
                       help="idle bits after each frame, 2-20 (default 3, as on original tapes)")
    audio.add_argument("--rate", type=int, choices=(22050, 44100, 48000, 96000), default=44100,
                       help="sample rate (default 44100)")
    audio.add_argument("--volume", type=number(0.05, 1.0), default=0.8,
                       help="peak level, 0.05-1.0 (default 0.8)")
    audio.add_argument("--square", action="store_true", help="square wave instead of sine")
    audio.add_argument("--tone", type=number(1000, 1700), metavar="HZ",
                       help="frequency of the 0 tone; the 1 tone is twice this (default 1302.08, "
                            "as the SCELBI hardware makes)")
    if len(sys.argv) == 1 or sys.argv[1].lower() in HELP_WORDS:
        parser.print_help()
        return
    args = parser.parse_args()
    try:
        sys.exit(convert(args))
    except (ConvertError, OSError) as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
