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

TRIGGER = 15                # Pico GPIO15 (physical pin 20)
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

@rp2.asm_pio(set_init=rp2.PIO.OUT_LOW)
def pio_hyper_fast():
    wrap_target()
    set(pins, 1)
    set(pins, 0)
    wrap()                      # wraps in zero time

#---------------------------------------------

dma_trashcan = bytearray(4)
dma_toggle_bit = bytearray(4)
dma_toggle_bit[2] = 0x02        # equiv to 1 << 17

def pps_handler(pin):
    '''
    print("Interrupt triggered:", pps.value(), sm[0].rx_fifo())
    print("0x%8.8x" % mem32[IO_BANK0_BASE+0x4+(0x08*TRIGGER)])
    '''

    if pps.value():
        print("Gate Closed (%f s)" % gtime)

        # read the count (X register)
        sm[1].active(0)
        sm[1].exec("mov(isr, x)")
        sm[1].exec("push()")
        if sm[1].rx_fifo():
            count = ((sm[1].get() ^ 0xFFFFFFFF) + 1) & 0xFFFFFFFF
            print("Counter %d" % count)
            if count:
                print("Frequency = %f Hz" % (count / gtime))

        # clear the count (X register)
        sm[1].exec("set(x,0)")
        sm[1].active(1)

    else:
        print("Gate Open")

if __name__ == "__main__":
    global pps, sm, gtime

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

    # create IRQ to monitor/process when the PPS triggers
    pps = Pin(FAKE_PPS_GPIO, Pin.IN, Pin.PULL_DOWN)
    pps.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=pps_handler)

    # PPS statemachine (used for gate timing)
    sm = []
    sm.append(rp2.StateMachine(0, pio_fake_pps, freq=128_000_000,
                           set_base=Pin(FAKE_PPS_GPIO)))
    sm[0].put(6_399_993)        # process time = 50ms
    '''
    sm[0].put(12_799_992)       # gate time = 0.1s
    gtime = 0.1
    sm[0].put(25_599_992)       # gate time = 0.2s
    gtime = 0.2
    sm[0].put(63_999_992)       # gate time = 0.5s
    gtime = 0.5
    '''
    sm[0].put(127_999_992)      # gate time = 1s
    gtime = 1.0
    '''
    sm[0].put(639_999_992)      # gate time = 2s
    gtime = 2.0
    sm[0].put(1_279_999_992)    # gate time = 5s
    gtime = 5.0
    sm[0].put(1_279_999_992)    # gate time = 10s
    gtime = 10.0
    sm[0].put(2_559_999_992)    # gate time = 20s
    gtime = 20.0
    '''

    # Counter Statemachine
    sm.append(rp2.StateMachine(1, pio_counter, freq=freq(),
                           jmp_pin=Pin(TRIGGER)))

    # ensure gate is 'open' to start with...
    j= IO_BANK0_BASE + 0x04 + (0x08 * TRIGGER)
    mem32[j] = (mem32[j] & 0xFFFDFFFF)

    # generate test signal
    '''
    sm.append(rp2.StateMachine(2, pio_hyper_fast, freq=freq()//2,
                           set_base=Pin(TRIGGER-1)))
    '''
    sm.append(rp2.StateMachine(2, pio_fake_pps, freq=128_000_000,
                           set_base=Pin(TRIGGER-1)))
    '''
    # 1KHz output, 50% duty
    sm[2].put(63993)           # Pulse = 50% duty
    sm[2].put(63994)           # Loop  = 1KHz
    '''
    # 1MHz output, 50% duty
    sm[2].put(61)              # Pulse = 50% duty
    sm[2].put(54)              # Loop  = 1MHz

    # Configure DMA to toggle bit17 of GPIOx_CTRL to emulate gate
    dma_toggle = rp2.DMA()
    dma_clear = rp2.DMA()

    dma_toggle_ctrl = dma_toggle.pack_ctrl(
        size=2,                         # 4-byte transfers
        inc_read=False,
        inc_write=False,
        high_pri = True,
        chain_to = dma_clear.channel,
        enable=True)

    dma_clear_ctrl = dma_clear.pack_ctrl(
        treq_sel=4,                     # rate limit to DREQ_PIO0_RX0
        size=2,                         # 4-byte transfers
        inc_read=False,
        inc_write=False,
        high_pri = True,
        chain_to = dma_toggle.channel,
        enable=True)

    dma_toggle.config(
        read=dma_toggle_bit,                        # bit17 = 1 << 17
        write=IO_BANK0_BASE+0x1004+(0x08*TRIGGER),  # atomic XOR of GPIOx_CTRL
        count=1,
        ctrl=dma_toggle_ctrl,
        trigger=False)

    dma_clear.config(
        read=sm[0],                     # read rx_fifo() to clear it,
        write=dma_trashcan,             # discard data...
        count=1,
        ctrl=dma_clear_ctrl,
        trigger=True)

    # Start all the statemachines
    for m in sm:
        m.active(1)

    # wait and process triggers
    while True:
        sleep(0.1)
