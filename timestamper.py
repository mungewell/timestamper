'''
Copyright 2026 by Simon Wood <simon@mungewell.org>

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the “Software”),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED “AS IS”, WITHOUT WARRANTY OF ANY KIND, EXPRESS
OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
IN THE SOFTWARE.
'''

from machine import Pin, mem32, freq
from utime import sleep, ticks_us, ticks_add
from os import uname
import rp2

from sys import exit

USE_CLK_GPOUT0 = False      # or use CLK_GPOUT1 instead

RELAY_OFFSET = 5            # SM1 of PIO-1 block
TRIGGER_OFFSET = 2          # SM2 of PIO-0 block

TRIGGERS = [14,15]          # pico gpio15 (physical pin 20)
#TRIGGERS = [14,15,16]
#TRIGGERS = [14,15,16,17]

INVERT = [True, False, False, False]
GATE = True

# optional test output, available if less than 4 triggers
FAKE_PPS_GPIO = 13          # Pico GPIO13 (physical pin 17)

if 'W with' in uname().machine:
    FRACTIONAL_BITS = 6         # stock Pico-W/2W can not cope with 256MHz CPU
    USE_CLK_GPOUT0 = True       # GPIO21/CLK_GPOUT1 is already in use
else:
    FRACTIONAL_BITS = 7

if 'RP2040' in uname().machine:
    print("Running on RP2040")

    CLOCKS_BASE = 0x40008000
    IO_BANK0_BASE = 0x40014000
    TIMERBASE = 0x40054000
    PIO0_BASE = 0x50200000
    PIO1_BASE = 0x50300000

    FUNC_CLOCK_GPOUT = 8
    DIV_OFFSET = 8
    REF_CLK = 0xA
    WATCHDOG_COUNT = 0x40058000 + 0x2C
else:
    # Pico2 uses different addressing and bit fields!!!
    print("Running on RP2350")

    CLOCKS_BASE = 0x40010000
    IO_BANK0_BASE = 0x40028000
    TIMERBASE = 0x400b0000      # Timer0
    #TIMERBASE = 0x400b8000      # Timer1
    PIO0_BASE = 0x50200000
    PIO1_BASE = 0x50300000

    FUNC_CLOCK_GPOUT = 9
    DIV_OFFSET = 16
    REF_CLK = 0xB
    WATCHDOG_COUNT = 0x40108000 + 0x20

#---------------------------------------------
# PIO PROGRAMS

@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW)
def pio_sync_gpclk():
    pull(block)
    mov(y, osr)

    label("reset")
    mov(x, y)

    wrap_target()
    label("wait_for_high")
    jmp(pin, "pin_is_high")
    wrap()

    label("pin_is_high")
    irq(clear, 4)               # immediately trigger Sync
    push(noblock)

    label("wait_for_low")
    jmp(pin, "wait_for_low")

    jmp(x_dec, "wait_for_high2")
    jmp("reset")

    label("wait_for_high2")
    jmp(pin, "wait_for_low")
    jmp("wait_for_high2")

@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW, fifo_join=rp2.PIO.JOIN_RX)
def pio_detect_rising_counter():
    mov(x, null)
    jmp(x_dec, "sync_1")
    label("sync_1")
    jmp(x_dec, "sync_2")
    label("sync_2")

    irq(block, 4)               # Wait for sync'ed start,
                                # then count every 2 cycles
    label("synced")
    jmp(x_dec, "dec_1")         # Dec X, jump not important
    label("dec_1")
    jmp(pin, "synced")          # jump if pin is still high
                                # fall-through when pin low
    label("wait_for_it")
    wrap_target()
    jmp(x_dec, "dec_2")         # Dec X, jump not important
    label("dec_2")
    jmp(pin, "trigger")         # THE trigger, pin has gone high
    wrap()                      # fall-through wraps in zero time

    label("trigger")
    mov(isr, invert(x))         # inverted down count -> up count
    push(noblock)
    jmp(x_dec, "dec_3")         # Dec X, jump not important
    label("dec_3")
    jmp(x_dec, "triggered")     # Dec X, jump not important

    label("triggered")
    jmp(x_dec, "dec_4")         # Dec X, jump not important
    label("dec_4")
    jmp(pin, "triggered")       # jump if pin is still high
                                # fall-through when pin low
    jmp(x_dec, "dec_5")
    label("dec_5")
    jmp("wait_for_it")

@rp2.asm_pio()
def pio_relay():
    wrap_target()

    pull(block)                 # Pull 32-bit from TX-FIFO to OSR
    mov(isr, osr)               # copy OSR to ISR
    push(block)                 # Push 32-bit from ISR to RX-FIFO
    
    wrap()

@rp2.asm_pio(set_init=rp2.PIO.OUT_LOW)
def pio_fake_pps():
    pull(block)                 # Pull the 'pulse length' (640_000-7=639_993 for 5ms at 128MHz)
    mov(isr, osr)               # use ISR a 32-bit storage register

    pull(block)                 # Pull the 'loop length' (128_000_000-pulse-8=127_359_994 for 1s at 128MHz)
    mov(x, osr)

    wrap_target()
    mov(y, isr)
    push(noblock)               # signal start of HIGH for optional DMA trigger
    set(pins, 1)                # Drive output pin HIGH for pre-programmed 'pulse length'
    mov(isr, y)

    label("delay_pulse")
    jmp(y_dec, "delay_pulse")

    pull(noblock)               # Optionally update the 'loop length':
    mov(x, osr)                 # 'A nonblocking PULL on an empty FIFO has the same effect as MOV OSR, X.'
    mov(y, isr)

    push(noblock)               # signal start of HIGH for optional DMA trigger
    set(pins, 0)                # Drive output pin LOW for re-programmable 'loop length'
    mov(isr, y)
    mov(y, x)

    label("delay_loop")
    jmp(y_dec, "delay_loop")
    wrap()

#---------------------------------------------

TICKS_FR_PERIOD = 1 << (30 + FRACTIONAL_BITS)
TICKS_FR_MAX = TICKS_FR_PERIOD - 1
TICKS_FR_HALF = TICKS_FR_PERIOD // 2

def ticks_diff_fr(ticks1, ticks2):
    diff = (ticks1 - ticks2) & TICKS_FR_MAX
    diff = ((diff + TICKS_FR_HALF) & TICKS_FR_MAX) - TICKS_FR_HALF
    return diff

def ticks_add_fr(ticks, delta):
    return (ticks + delta) & TICKS_FR_MAX

class timestamp(object):
    def __init__(self):
        self.value = None
        self.prev = None
        self.locked = None
        self.correlation = 0xAAAAAAAA
        self.corbits = 8

    def reset_lock(self, corbits = 8):
        if int(corbits) > 1 and int(corbits) <= 32:
            self.corbits = int(corbits)

        self.locked = None
        self.correlation = 0xAAAAAAAA

    def flush_fifos(self, sm_usec, sm_pio, purge=False):
        e = False
        c = sm_usec.rx_fifo()
        if c == 4:
            c += sm_usec.tx_fifo()
        if c == 8:
            e = True

        if purge:
            # forcefully remove everything
            while sm_usec.rx_fifo():
                data = sm_usec.get()
            while sm_pio.rx_fifo():
                data = sm_pio.get()
        else:
            for i in range(c):
                if sm_usec.rx_fifo():
                    sm_usec.get()
                else:
                    e = True
                if sm_pio.rx_fifo():
                    sm_pio.get()
                else:
                    e = True

        return e

    def blend_fifos(self, sm_usec, sm_pio):
        usec_data = None
        pio_data = None

        if sm_usec.rx_fifo():
            usec_data = sm_usec.get() & 0x3FFFFFFF

            if sm_pio.rx_fifo():
                if sm_pio.rx_fifo():
                    pio_data = sm_pio.get()
            else:
                # something went very wrong...
                print("Something bad happened!")
                self.flush_fifos(sm_usec, sm_pio, True)
                return False

        if usec_data is not None and pio_data is not None:
            # XOR the usec and PIO data, ie comapare odd/even of the lowest (whole) digit
            test_bit = (usec_data & 1) ^ ((pio_data >> FRACTIONAL_BITS) & 1)
            self.correlation = ((self.correlation & 0x7FFFFFFF) << 1) + test_bit

            if self.locked is None:
                corr_test = (1 << self.corbits) - 1
                if (self.correlation & corr_test) == corr_test:
                    self.locked = False
                elif (self.correlation & corr_test) == 0:
                    self.locked = True

            if self.locked is None:
                # just store integer value
                self.prev = self.value
                self.value = usec_data << FRACTIONAL_BITS
            else:
                if test_bit == self.locked:
                    # correct for late DMA
                    usec_data = ticks_add(usec_data, -1)
                    #log("Late DMA")

                # blend together
                self.prev = self.value
                self.value = (usec_data << FRACTIONAL_BITS) + \
                        (pio_data & ((1 << FRACTIONAL_BITS) - 1))

            return True
        return False

    def display(self, ref = None):
        neg = False
        if self.value is None:
            return ""
        if ref is None:
            value = self.value
        else:
            value = ticks_diff_fr(self.value, ref)
            if value < 0:
                neg = True
                value = ticks_diff_fr(ref, self.value)

        s_value = str(value >> FRACTIONAL_BITS)
        if self.locked is None:
            return("%s%s" % ("-" if neg else "", s_value))

        return("%s%s.%s" % ("-" if neg else "", s_value, \
                ("{:.9f}".format((value & ((1<<FRACTIONAL_BITS)-1)) * \
                (1/(1<<FRACTIONAL_BITS)))).split(".")[1]))

#---------------------------------------------

def nudge_lock(sm):
    # Enable CLOCK_GPOUT0 at same divisor/phase as 1us counter
    # so that PIO blocks can sync to it...
    if 'RP2040' in uname().machine:
        divider = mem32[WATCHDOG_COUNT] & 0x1FF
    else:
        divider = mem32[WATCHDOG_COUNT-4] & 0x1FF

    # select pin mode CLOCK_GPOUT0 (Func F8/F9) on GPIO21
    if USE_CLK_GPOUT0:
        # use GPOUT0 (GPIO21)
        mem32[IO_BANK0_BASE + 0xAC] = FUNC_CLOCK_GPOUT
        '''
        # RP2350 can also use GPOUT0 (GPIO13)
        mem32[IO_BANK0_BASE + 0x6C] = FUNC_CLOCK_GPOUT
        '''

        # select divider to match Watchdog's 1us tick, derrived from Ref-Clk
        mem32[CLOCKS_BASE + 0x00] = 0
        mem32[CLOCKS_BASE + 0x04] = divider << DIV_OFFSET
        mem32[CLOCKS_BASE + 0x00] = (1 << 11) + (REF_CLK << 5)
    else:
        # use GPOUT1 (GPIO23) instead
        mem32[IO_BANK0_BASE + 0xBC] = FUNC_CLOCK_GPOUT
        '''
        # RP2350 can also use GPOUT1 (GPIO15)
        mem32[IO_BANK0_BASE + 0x7C] = FUNC_CLOCK_GPOUT
        '''

        # select divider to match Watchdog's 1us tick, derrived from Ref-Clk
        mem32[CLOCKS_BASE + 0x0C] = 0
        mem32[CLOCKS_BASE + 0x10] = divider << DIV_OFFSET
        mem32[CLOCKS_BASE + 0x0C] = (1 << 11) + (REF_CLK << 5)

    loops = divider * 2
    count = 2
    print("Ready to nudge-lock to 1us Tick")
    while True:
        if sm.rx_fifo():
            data = sm.get()
            if 'RP2040' in uname().machine:
                data = (data >> 11)
            #print("Watchdog/Tick-Gen Countdown 0x%3.3x" % (data & 0x1FF))

            count -= 1
            if count == 0:
                if (data & 0x1FF) != divider:
                    loops -= 1
                    if loops == 0:
                        print("Nudge-Lock Fail")
                        return False

                    # nudge CLOCK_GPOUT0 to change phase slightly
                    if USE_CLK_GPOUT0:
                        #print("Nudge CLOCK_GPOUT0")
                        mem32[CLOCKS_BASE + 0x00] = mem32[CLOCKS_BASE + 0x00] | (1 << 20)
                        mem32[CLOCKS_BASE + 0x00] = mem32[CLOCKS_BASE + 0x00] & 0xFFEFFFFF
                    else:
                        #print("Nudge CLOCK_GPOUT1")
                        mem32[CLOCKS_BASE + 0x0C] = mem32[CLOCKS_BASE + 0x0C] | (1 << 20)
                        mem32[CLOCKS_BASE + 0x0C] = mem32[CLOCKS_BASE + 0x0C] & 0xFFEFFFFF
                    count = 2
                else:
                    print("Nudge-Lock Success")
                    return True

#---------------------------------------------

dma_trashcan = bytearray(4)

if __name__ == "__main__":
    # set the CPU clock, to allow PIO cycle to match to 1us
    if FRACTIONAL_BITS == 7:
        if freq() != 256000000:
            freq(256000000)
    elif FRACTIONAL_BITS == 6:
        if freq() != 128000000:
            freq(128000000)
    elif FRACTIONAL_BITS == 8 and 'RP2350' in uname().machine:
        # Normal brownout
        machine.mem32[0x4010001c] = 0x5AFE0091
        sleep(0.1)

        # More forgiving flash timing
        machine.mem32[0x400d000c] = 0x60007304

        # Unlock VREG CTRL
        machine.mem32[0x40100004] = 0x5AFEA150

        # 1.7V
        # WARNING CHIP MAY GET HOT!!
        machine.mem32[0x4010000c] = 0x5AFE0150
        sleep(0.1)

        if freq() != 512000000:
            freq(512000000)
    else:
        print("FRACTIONAL_BITS=%d not supported" % FRACTIONAL_BITS)
        exit(1)
    print("CPU Freq:", freq())

    # Set up the state machines to run as fast a possible
    print("Setting up StateMachines")
    sync = []
    treq_sel = [4,5,14,15]
    if USE_CLK_GPOUT0:
        gpoutx = 21
    else:
        gpoutx = 23

    for i in range(min(2,len(TRIGGERS))):
        sync.append(rp2.StateMachine(i, pio_sync_gpclk, freq=freq(),
                jmp_pin=Pin(gpoutx if i==0 else TRIGGERS[i])))
    if len(TRIGGERS) > 2 and 'RP2350' in uname().machine:
        # move relays to 3rd PIO block
        RELAY_OFFSET = 8
        for i in range(len(TRIGGERS)-2):
            sync.append(rp2.StateMachine(6+i, pio_sync_gpclk, freq=freq(),
                    jmp_pin=Pin(gpoutx if i==0 else TRIGGERS[2+i])))

    # 'detect' only triggers DMA every x inputs, to give script time to process
    sync[0].put(2_000)
    sync[0].active(1)
    if len(sync) > 2:
        sync[2].put(2_000)
        sync[2].active(1)

    relays = []
    for i in range(len(sync)):
        relays.append(rp2.StateMachine(RELAY_OFFSET + i, pio_relay, freq=freq()))
    for m in relays:
        m.active(1)

    # Security system disables DMA access by default... re-enable it
    if 'RP2350' in uname().machine:
        ACCESSCTRL_BASE = 0x40060000
        ACCESSCTRL_PASSWORD = 0xACCE0000

        PERIPH_OFFSET = 0xD4            # TICKS
        mem32[ACCESSCTRL_BASE + PERIPH_OFFSET] = mem32[ACCESSCTRL_BASE + PERIPH_OFFSET] \
                                                 | ACCESSCTRL_PASSWORD | 0x40 | 0x08

    # Allocate DMA channel(s)
    print("Setting up DMA")
    dma_relay = []
    dma_detect = []
    dma_relay_ctrl = []
    dma_detect_ctrl = []

    #for i in range(len(sync)):
    for i in range(1):                      # Only need to use 1 sync sm to align CLK_GPOUTx:
        dma_relay.append(rp2.DMA())
        dma_detect.append(rp2.DMA())

        # configure DMA to read current watchdog count when triggered
        dma_relay_ctrl.append(dma_relay[i].pack_ctrl(
            size=2,                         # 4-byte transfers
            inc_read=False,                 # Don't Increment read address each time you send
            inc_write=False,                # Write address stays the same (the Pio TX-FIFO)

            high_pri = True,
            chain_to = dma_detect[i].channel,
            enable=True))

        dma_detect_ctrl.append(dma_detect[i].pack_ctrl(
            treq_sel=treq_sel[i],           # rate limit to DREQ_PIO0_RX0, etc
            size=2,                         # 4-byte transfers
            inc_read=False,                 # Don't Increment read address each time you send
            inc_write=False,                # Write address stays the same (the Pio TX-FIFO)

            high_pri = True,
            chain_to = dma_relay[i].channel,
            enable=True))

        # Begin data transfer:
        dma_relay[i].config(
            read=WATCHDOG_COUNT,
            write=relays[i],                # relay's tx_fifo(),
            count=1,
            ctrl=dma_relay_ctrl[i],
            trigger=False)

        dma_detect[i].config(
            read=sync[i],                   # read rx_fifo() to clear it,
            write=dma_trashcan,             # discard data...
            count=1,
            ctrl=dma_detect_ctrl[i],
            trigger=True)

        # repeated attempts to enable 1us counter output, may fail
        for j in range(5, 0, -1):
            if nudge_lock(relays[i]) == True:
                break
            if j == 1:
                print("Failed to nudge-lock")
                exit(1)

        dma_detect[i].active(0)

    trigs = []
    for i in range(len(sync)):
        # Set pull up/pull down resistors
        if INVERT[i]:
            pin = Pin(TRIGGERS[i], Pin.IN, Pin.PULL_UP)
        else:
            pin = Pin(TRIGGERS[i], Pin.IN, Pin.PULL_DOWN)

        trigs.append(rp2.StateMachine(TRIGGER_OFFSET + i, pio_detect_rising_counter, \
                    freq=freq(), jmp_pin=Pin(TRIGGERS[i])))

        # Invert the input trigger sense, via the GPIOx_CTRL register function
        j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[i])
        mem32[j] = (mem32[j] & 0xFFFCFFFF) + (INVERT[i] << 16) + (GATE << 17)

    if i < 2:
        # Fake PPS output for testing, last SM of PIO-1
        print("Enabling Fake PPS output")
        trigs.append(rp2.StateMachine(RELAY_OFFSET + 2, pio_fake_pps, freq=128_000_000,
                               set_base=Pin(FAKE_PPS_GPIO)))
        trigs[i+1].put(639_993)         # Pulse = 5ms
        trigs[i+1].put(127_359_994)     # Loop  = 1s

        '''
        # 1KHz output, 50% duty
        trigs[i+1].put(63993)           # Pulse = 50% duty
        trigs[i+1].put(63994)           # Loop  = 1KHz

        # 1MHz output, 50% duty
        trigs[i+1].put(61)              # Pulse = 50% duty
        trigs[i+1].put(54)              # Loop  = 1MHz
        '''
    elif i == 2:
        # Fake 1PPS output for testing, last SM of PIO-2
        print("Enabling Fake PPS output")
        trigs.append(rp2.StateMachine(RELAY_OFFSET + 3, pio_fake_pps, freq=128_000_000,
                               set_base=Pin(FAKE_PPS_GPIO)))
        trigs[i+1].put(639_998)         # Pulse = 5ms
        trigs[i+1].put(127_359_994)     # Loop  = 1s

    print("Starting Trigger StateMachines, confirm sync'ed to 1us tick")
    for m in trigs:
        m.active(1)
        sleep(0.1)
    while True:
        # test by reading current instruction of SM2 of PIO-0
        inst = mem32[PIO0_BASE + 0x108]
        if inst != 0xA023:      # 'irq(block, 4)'
            break
        #print("Waiting... Instruction 0x%8.8x" % inst)
    while len(sync) > 2:
        # test by reading current instruction of SM0 of PIO-1
        inst = mem32[PIO1_BASE + 0x0D8]
        if inst != 0xA023:      # 'irq(block, 4)'
            break
        #print("Waiting... Instruction 0x%8.8x" % inst)

    print("Shutdown Sync SM, reconfigure and restart")
    dma_relay[0].close()
    dma_detect[0].close()
    for m in sync:
        m.active(0)
        m.restart()

    # reset SM's JmpPin to match TRIGGERS
    mem32[PIO0_BASE+0xCC] = (mem32[PIO0_BASE+0xCC] & 0xE0FFFFFF) | (TRIGGERS[0] << 24)
    if len(sync) > 2:
        mem32[PIO1_BASE+0xFC] = (mem32[PIO1_BASE+0xFC] & 0xE0FFFFFF) | (TRIGGERS[2] << 24)

    for m in sync:
        # flush any left over FIFO contents
        while m.rx_fifo():
            m.get()

        m.put(0)                    # trigger DMA every trigger occurance
        m.active(1)

    # reconfigure DMA to read 1us counter and restart it
    dma_relay = []
    dma_detect = []
    dma_relay_ctrl = []
    dma_detect_ctrl = []

    '''
    for m in relays:
        print("Before DMA init", m.rx_fifo(), m.tx_fifo())
    '''
    for i in range(len(sync)):
        dma_relay.append(rp2.DMA())
        dma_detect.append(rp2.DMA())

        # configure DMA to read current watchdog count when triggered
        dma_relay_ctrl.append(dma_relay[i].pack_ctrl(
            size=2,                         # 4-byte transfers
            inc_read=False,                 # Don't Increment read address each time you send
            inc_write=False,                # Write address stays the same (the Pio TX-FIFO)

            high_pri = True,
            chain_to = dma_detect[i].channel,
            enable=True))

        dma_detect_ctrl.append(dma_detect[i].pack_ctrl(
            treq_sel=treq_sel[i],           # rate limit to DREQ_PIO0_RX0, etc
            size=2,                         # 4-byte transfers
            inc_read=False,                 # Don't Increment read address each time you send
            inc_write=False,                # Write address stays the same (the Pio TX-FIFO)

            high_pri = True,
            chain_to = dma_relay[i].channel,
            enable=True))

        # Begin data transfer:
        dma_relay[i].config(
            read=TIMERBASE + 0x28,          # Address of TIMERAWL Register (u-sec counter)
            write=relays[i],                # relay's tx_fifo(),
            count=1,
            ctrl=dma_relay_ctrl[i],
            trigger=False)

        dma_detect[i].config(
            read=sync[i],                   # rx_fifo(),
            write=dma_trashcan,             # discard data...
            count=1,
            ctrl=dma_detect_ctrl[i],
            trigger=True)


    for m in relays:
        print("FIFO After DMA init:", m.rx_fifo(), m.tx_fifo())
        while m.rx_fifo():
            m.get()     # don't understand how FIFO is set with inverted trigger?

    # create timestamp objects
    print("Go...")
    timestamps = []
    for i in range(len(sync)):
        timestamps.append(timestamp())

        # and 'open' gate for each
        j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[i])
        mem32[j] = (mem32[j] & 0xFFFDFFFF)

    '''
    sleep(2)
    # test flush mechanism
    for i in range(len(sync)):
        print("flush %d: %d" % (i, timestamps[i].flush_fifos(relays[i], trigs[i])))
    '''

    while True:
        for i in range(len(sync)):
            if not timestamps[i].blend_fifos(relays[i], trigs[i]):
                continue
            if timestamps[i].value is not None:
                print("%d : 0x%16.16x = %s (" % (i, timestamps[i].value, timestamps[i].display()), end="")
                if timestamps[i].prev is not None:
                    print(" %d'->%d: %s" % ( \
                        i, i, timestamps[i].display(timestamps[i].prev)), end="")

                if i == 0:
                    d = len(timestamps) - 1
                else:
                    d = i - 1
                if timestamps[d].value is not None:
                    print(" %d->%d: %s" % ( \
                        i, d, timestamps[i].display(timestamps[d].value)), end="")

                print(" )")
