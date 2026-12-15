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

TRIGGERS = [15,14]          # pico gpio15 (physical pin 20)
#TRIGGERS = [15,14,13]

INVERT = [False, True, True]

# optional test output, available if less than 4 triggers
FAKE_PPS_GPIO = 12          # Pico GPIO12 (physical pin 16)

USE_CLK_GPOUT0 = False      # or use CLK_GPOUT1 instead
COUNTER_MODE = False
GATE = True

RELAY_OFFSET = 5            # SM1 of PIO-1 block

if 'W with' in uname().machine:
    FRACTIONAL_BITS = 6         # stock Pico-W/2W can not cope with 256MHz CPU
    USE_CLK_GPOUT0 = True       # GPIO21/CLK_GPOUT1 is already in use
else:
    FRACTIONAL_BITS = 7

# Uncomment to force RP2350 to run at 512MHz
#FRACTIONAL_BITS = 8

if 'RP2040' in uname().machine:
    print("Running on RP2040")

    CLOCKS_BASE = 0x40008000
    IO_BANK0_BASE = 0x40014000
    TIMERBASE = 0x40054000
    DMA_BASE = 0x50000000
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
    DMA_BASE = 0x50000000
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

@rp2.asm_pio(out_init=rp2.PIO.OUT_LOW)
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

@rp2.asm_pio(sideset_init=rp2.PIO.OUT_LOW)
def pio_fake_pps():
    pull(block)                 # Pull the 'pulse length' (640_000-6=639_994 for 5ms at 128MHz)
    mov(isr, osr)               # use ISR a 32-bit storage register

    pull(block)                 # Pull the 'loop length' (128_000_000-pulse-7=127_359_995 for 1s at 128MHz)
    mov(x, osr)

    wrap_target()
    mov(y, isr)
    push(noblock) .side(1)      # Drive output pin HIGH for pre-programmed 'pulse length'
    mov(isr, y)

    label("delay_pulse")
    jmp(y_dec, "delay_pulse")

    pull(noblock)               # Optionally update the 'loop length':
    mov(x, osr)                 # 'A nonblocking PULL on an empty FIFO has the same effect as MOV OSR, X.'
    mov(y, isr)

    push(noblock) .side(0)      # Drive output pin LOW for re-programmable 'loop length'
    mov(isr, y)
    mov(y, x)

    label("delay_loop")
    jmp(y_dec, "delay_loop")
    wrap()

@rp2.asm_pio()
def pio_counter():
    set(x,0)

    label("start")
    wrap_target()
    jmp(pin, "trigger")         # THE trigger, pin has gone high
    wrap()                      # wraps in zero time

    label("trigger")
    jmp(x_dec, "dec_1")         # Dec X, jump not important
    label("dec_1")

    label("wait_for_low")
    jmp(pin, "wait_for_low")
    jmp("start")

#---------------------------------------------

TICKS_FR_PERIOD = 1 << 38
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

        # pause Relay, whilst counting how many entries are used
        sm_usec.active(0)
        c = sm_usec.rx_fifo()
        c += sm_usec.tx_fifo()
        sm_usec.active(1)

        # If there are 4 or more, we has possibly overflowed
        if c >= 4:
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
                self.value = usec_data << 8
            else:
                if test_bit == self.locked:
                    # correct for late DMA
                    usec_data = ticks_add(usec_data, -1)
                    #log("Late DMA")

                # blend together
                self.prev = self.value
                self.value = (usec_data << 8) + \
                        ((pio_data & ((1 << FRACTIONAL_BITS) - 1)) << (8-FRACTIONAL_BITS))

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

        s_value = str(value >> 8)
        if self.locked is None:
            return("%s%s" % ("-" if neg else "", s_value))

        return("%s%s.%s" % ("-" if neg else "", s_value, \
                ("{:.9f}".format((value & ((1<<8)-1)) * \
                (1/(1<<8)))).split(".")[1]))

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

dma_toggle_bit = bytearray(4)
dma_toggle_bit[2] = 0x02        # equiv to 1 << 17

dma_change_bit = bytearray(4)
if 'RP2040' in uname().machine:
    dma_change_bit[2] = 0x02            # DREQ equiv to 0x04 << 15
else:
    dma_change_bit[2] = 0x08            # DREQ equiv to 0x04 << 17

def gate_handler(pin):
    global gate_closed
    '''
    print("Interrupt triggered:", gate.value(), testsm[0].rx_fifo())
    print("0x%8.8x" % mem32[IO_BANK0_BASE+0x4+(0x08*TRIGGERS[0])])
    '''

    if gate.value():
        # read the count (X register)
        testsm[1].active(0)
        testsm[1].exec("mov(isr, x)")
        testsm[1].exec("push()")
        if testsm[1].rx_fifo():
            count = ((testsm[1].get() ^ 0xFFFFFFFF) + 1) & 0xFFFFFFFF
            print("Counter %d (%f s)" % (count, gate_time))
            if count:
                print("Frequency = %f Hz" % (count / gate_time))

        # clear the count (X register)
        testsm[1].exec("set(x,0)")
        testsm[1].active(1)

        gate_closed = True
    else:
        print()

if __name__ == "__main__":
    global testsm, gate, gate_time, gate_closed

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
    if USE_CLK_GPOUT0:
        gpoutx = 21
    else:
        gpoutx = 23

    trigs = []
    for i in range(len(TRIGGERS)):
        # Set pull up/pull down resistors
        if INVERT[i]:
            pin = Pin(TRIGGERS[i], Pin.IN, Pin.PULL_UP)
        else:
            pin = Pin(TRIGGERS[i], Pin.IN, Pin.PULL_DOWN)

        trigs.append(rp2.StateMachine(i, pio_detect_rising_counter, \
                    freq=freq(), jmp_pin=Pin(TRIGGERS[i])))

        # pre-load (un-used) TX_FIFOs so there's only 1 space left in each
        trigs[i].put(0)
        trigs[i].put(0)
        trigs[i].put(0)

        # Invert the input trigger sense, via the GPIOx_CTRL register function
        j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[i])
        mem32[j] = (mem32[j] & 0xFFFCFFFF) + (INVERT[i] << 16) + (GATE << 17)

    relays = []
    for i in range(len(trigs)):
        relays.append(rp2.StateMachine(RELAY_OFFSET + i, pio_relay, freq=freq()))
    for m in relays:
        m.active(1)

    print("Setting up SYNC")
    sync = []
    for i in range(1):      # only need one, but leave code structured for more
        sync.append(rp2.StateMachine(3+i, pio_sync_gpclk, freq=freq(),
                jmp_pin=Pin(gpoutx)))

    # 'detect' only triggers DMA every x inputs, to give script time to process
    sync[0].put(2_000)
    sync[0].active(1)
    if len(sync) > 2:
        sync[2].put(2_000)
        sync[2].active(1)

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
            treq_sel=7,                     # rate limit to DREQ_PIO0_RX3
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

        # repeated attempts to align with 1us clock, may fail
        for j in range(5, 0, -1):
            if nudge_lock(relays[i]) == True:
                break
            if j == 1:
                print("Failed to nudge-lock")
                exit(1)

        dma_detect[i].active(0)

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

    print("Shutdown Sync SM")
    dma_relay[0].close()
    dma_detect[0].close()
    for m in sync:
        m.active(0)

    testsm = []
    for i in range(1):
        # Fake PPS output for testing, last SM of PIO0
        print("Enabling Fake PPS output")

        if COUNTER_MODE:
            # create IRQ to monitor/process when the gate triggers
            gate_closed = False
            gate = Pin(FAKE_PPS_GPIO, Pin.IN, Pin.PULL_DOWN)
            gate.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=gate_handler)

        rp2.PIO(0).remove_program(pio_sync_gpclk)
        testsm.append(rp2.StateMachine(3, pio_fake_pps, freq=128_000_000,
                               sideset_base=Pin(FAKE_PPS_GPIO)))

        if COUNTER_MODE:
            # Counter Statemachine
            testsm.append(rp2.StateMachine(4, pio_counter, freq=freq(),
                                   jmp_pin=Pin(TRIGGERS[0])))

            # ensure gate is 'open' to start with...
            j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[0])
            mem32[j] = (mem32[j] & 0xFFFDFFFF)
            j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[1])
            mem32[j] = (mem32[j] & 0xFFFDFFFF)

            # Select gate time
            #testsm[0].put(6_399_994)        # process time = 50ms
            testsm[0].put(127_999_993)      # gate time = 1s
            '''
            testsm[0].put(12_799_993)       # gate time = 0.1s
            gate_time = 0.1
            testsm[0].put(25_599_993)       # gate time = 0.2s
            gate_time = 0.2
            testsm[0].put(63_999_993)       # gate time = 0.5s
            gate_time = 0.5
            '''
            testsm[0].put(127_999_993)      # gate time = 1s
            gate_time = 1.0
            '''
            testsm[0].put(639_999_993)      # gate time = 2s
            gate_time = 2.0
            testsm[0].put(1_279_999_993)    # gate time = 5s
            gate_time = 5.0
            testsm[0].put(1_279_999_993)    # gate time = 10s
            gate_time = 10.0
            testsm[0].put(2_559_999_993)    # gate time = 20s
            gate_time = 20.0
            '''

            # Configure DMA to toggle bit17 of GPIOx_CTRL to emulate gate
            dma_toggle = rp2.DMA()
            dma_toggle2 = rp2.DMA()
            dma_clear = rp2.DMA()

            dma_toggle_ctrl = dma_toggle.pack_ctrl(
                size=2,                         # 4-byte transfers
                inc_read=False,
                inc_write=False,
                high_pri = True,
                chain_to = dma_toggle2.channel,
                enable=True)

            dma_toggle2_ctrl = dma_toggle2.pack_ctrl(
                size=2,                         # 4-byte transfers
                inc_read=False,
                inc_write=False,
                high_pri = True,
                chain_to = dma_clear.channel,
                enable=True)

            dma_clear_ctrl = dma_clear.pack_ctrl(
                treq_sel=7,                     # rate limit to DREQ_PIO0_RX3
                size=2,                         # 4-byte transfers
                inc_read=False,
                inc_write=False,
                high_pri = True,
                chain_to = dma_toggle.channel,
                enable=True)

            dma_toggle.config(
                read=dma_toggle_bit,                            # bit17 = 1 << 17
                write=IO_BANK0_BASE+0x1004+(0x08*TRIGGERS[0]),  # atomic XOR of GPIOx_CTRL
                count=1,
                ctrl=dma_toggle_ctrl,
                trigger=False)

            dma_toggle2.config(
                read=dma_toggle_bit,                            # bit17 = 1 << 17
                write=IO_BANK0_BASE+0x1004+(0x08*TRIGGERS[1]),  # atomic XOR of GPIOx_CTRL
                count=1,
                ctrl=dma_toggle2_ctrl,
                trigger=False)

            dma_clear.config(
                read=testsm[0],                 # read rx_fifo() to clear it,
                write=dma_trashcan,             # discard data...
                count=1,
                ctrl=dma_clear_ctrl,
                trigger=True)
        else:
            testsm[i].put(639_994)          # Pulse = 5ms
            testsm[i].put(127_359_995)      # Loop  = 1s
            '''
            # 1KHz output, 50% duty
            testsm[i].put(63994)            # Pulse = 50% duty
            testsm[i].put(63995)            # Loop  = 1KHz

            # 1MHz output, 50% duty
            testsm[i].put(62)               # Pulse = 50% duty
            testsm[i].put(55)               # Loop  = 1MHz
            '''

    for m in testsm:
        m.active(1)

    # configure multiple DMA to read 1us counter and restart them
    dma_setdreq = []
    dma_timestamp = []

    dma_setdreq_ctrl = []
    dma_timestamp_ctrl = []

    for i in range(len(trigs)):
        dma_setdreq.append(rp2.DMA())
        dma_timestamp.append(rp2.DMA())

        # configure DMA to read current watchdog count when triggered
        dma_setdreq_ctrl.append(dma_setdreq[i].pack_ctrl(
            treq_sel=i,                     # DREQ_PIO0_TX0 (auto-switched to/from DREQ_PIO0_RX0)
            size=2,                         # 4-byte transfers
            inc_read=False,
            inc_write=False,
            chain_to = dma_timestamp[i].channel,
            enable=True))

        dma_timestamp_ctrl.append(dma_timestamp[i].pack_ctrl(
            size=2,                         # 4-byte transfers
            inc_read=False,
            inc_write=False,
            chain_to = dma_setdreq[i].channel,
            enable=True))

        # enable (in reverse order)
        dma_timestamp[i].config(
            read=TIMERBASE + 0x28,                  # address of timerawl register (u-sec counter)
            write=relays[i],
            count=1,
            ctrl=dma_timestamp_ctrl[i],
            trigger=False)

        dma_setdreq[i].config(
            read=dma_change_bit,                                    # sets to DREQ_PIO0_RXx
            write=DMA_BASE+0x100c+(0x40*dma_setdreq[i].channel),    # atomic XOR of CHx_CTRL_TRIG
            count=2,                                # 2x, so it waits for new DREQ token from PIO
            ctrl=dma_setdreq_ctrl[i],
            trigger=True)

    # create timestamp objects
    print("Go...")
    timestamps = []
    for i in range(len(trigs)):
        timestamps.append(timestamp())

        # and 'open' gate for each
        if not COUNTER_MODE or i > 1:
            j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGERS[i])
            mem32[j] = (mem32[j] & 0xFFFDFFFF)

    '''
    sleep(2)
    # test flush mechanism
    for i in range(len(trigs)):
        print("flush %d: %d" % (i, timestamps[i].flush_fifos(relays[i], trigs[i])))
    '''

    while COUNTER_MODE:
        if gate_closed:
            for i in range(len(trigs)):
                for j in range(trigs[i].rx_fifo()):
                    if timestamps[i].blend_fifos(relays[i], trigs[i]):
                        print("%d : 0x%10.10x = %s" % (i, timestamps[i].value, timestamps[i].display()))
                timestamps[i].flush_fifos(relays[i], trigs[i], True)
            if timestamps[0].prev is not None:
                print("Freq:", 256_000_000 / ticks_diff_fr(timestamps[0].value, timestamps[0].prev))
                if timestamps[1].value is not None:
                    if ticks_diff_fr(timestamps[1].value, timestamps[0].value):
                        print("Duty:", ticks_diff_fr(timestamps[1].value, timestamps[0].value)/ \
                                ticks_diff_fr(timestamps[0].value, timestamps[0].prev))
                    else:
                        print("Duty=", ticks_diff_fr(timestamps[1].prev, timestamps[0].prev)/ \
                                ticks_diff_fr(timestamps[0].value, timestamps[0].prev))
            gate_closed = False

    while True:
        for i in range(len(trigs)):
            if not timestamps[i].blend_fifos(relays[i], trigs[i]):
                continue
            if timestamps[i].value is not None:
                print("%d : 0x%10.10x = %s (" % (i, timestamps[i].value, timestamps[i].display()), end="")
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
