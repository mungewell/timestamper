# timestamper
Pico/Pico2 microPython script to accurate timestamp multiple inputs to &lt;10ns precision.

The script off-loads **all** of the time sensitive actions to a combination of the PIO and DMA peripherals, meaning that any glitch/latency/delay in the CPU timing is NOT critical. The CPU frequency is chosen specifically so that the binary count from the PIO exactly matches as a 'fractional micro-second' value, meaning 256MHz for 7-bits to give 7.8125ns steps, or 512MHZ for 8-bits to give 3.90625ns steps.

Using the PIO FIFOs adds another advantage; in that the timestamps are held until the CPU processes them. The script configures the RX FIFO to be 8 'deep' and the fast PIO counter has a re-trigger time limit of 10 CPU cycles, meaning that it can capture a short burst of triggers. All the PIO blocks are running in parallel so that a trigger on one does not prevent the accurate timestamp of another, although the DMA channel(s) may be constrained - _the 'nudge lock' scheme provides a way to correct a late/slow DMA from the microsecond counter_.

By default the script monitors 2 inputs (limit for RP2040) with 7-bit precision, but can increase to 4 inputs with RP2350. The RP2350 can also be overclocked to 512MHz, this produces little heat as the CPU is effective idle when the script is running.

# How 'nudge lock' works.

In order to combine the fast PIO count (up-to 3.9ns steps) with the micro-second counter, the PIO must be started with specific timing. For this we use 'GPOUTx' set to 1MHZ, the same as the microsecond clock. When started the phase of 'GPOUTx' is random, so we use a PIO to read the microsecond tick countdown at the instant that 'GPOUTx' goes high - when the phase matched this value will be maximum value (ie division of 'REF_CLK'). If the phase does not match the 'GPOUTx' clock is 'nudged' (hence the name of the technique) to alter it's phase slightly.

Once 'locked' we can use this instant to synchronize the (multiple) fast PIO counter(s) via an inter-PIO interrupt. The interrupts are only common within a PIO block, so if we are using more than 2 input triggers, we need to duplicate the sync mechanism in the additional PIO block.

Once 'synchronized', we can re-purpose/re-config the sync PIO to trigger the DMA read of the micro-second counter, whose value is combined with the fast PIO counter (3.8ns steps) to form the whole timestamp value. This value is aligned with the response from `ticks_us()`, so can be programmatically used/compare. The `ticks_us()` value wraps at 30-bits (every 1073s), so we impose the same restriction on our timestamp value.

![Functional Block Diagram](https://github.com/mungewell/timestamper/blob/main/nudge_lock.png)


# Example

Here I used the script to timestamp the 1PPS signals from 2 different GPS receivers, with CPU overclocked to 512MHz (giving 3.8ns steps):
```
1 : 0x0000000e430f0483 = 239275780.511718760 (1'->1: 999998.460937500 1->0: 999998.550781240 )
0 : 0x0000000e430f0467 = 239275780.402343760 (0'->0: 999998.441406240 0->1: -0.109375000 )
0 : 0x0000000e525142e1 = 240275778.878906240 (0'->0: 999998.476562500 0->1: 999998.367187500 )
1 : 0x0000000e525142f7 = 240275778.964843760 (1'->1: 999998.453125000 1->0: 0.085937500 )
1 : 0x0000000e6193816b = 241275777.417968760 (1'->1: 999998.453125000 1->0: 999998.539062500 )
0 : 0x0000000e61938152 = 241275777.320312500 (0'->0: 999998.441406240 0->1: -0.097656250 )
0 : 0x0000000e70d5bfc4 = 242275775.765625000 (0'->0: 999998.445312500 0->1: 999998.347656240 )
1 : 0x0000000e70d5bfdd = 242275775.863281200 (1'->1: 999998.445312500 1->0: 0.097656250 )
0 : 0x0000000e8017fe35 = 243275774.207031240 (0'->0: 999998.441406240 0->1: 999998.343750000 )
1 : 0x0000000e8017fe50 = 243275774.312500000 (1'->1: 999998.449218760 1->0: 0.105468750 )
0 : 0x0000000e8f5a3cae = 244275772.679687500 (0'->0: 999998.472656240 0->1: 999998.367187500 )
1 : 0x0000000e8f5a3cc4 = 244275772.765625000 (1'->1: 999998.453125000 1->0: 0.085937500 )
1 : 0x0000000e9e9c7b38 = 245275771.218750000 (1'->1: 999998.453125000 1->0: 999998.539062500 )
0 : 0x0000000e9e9c7b1f = 245275771.121093750 (0'->0: 999998.441406240 0->1: -0.097656250 )
0 : 0x0000000eaddeb990 = 246275769.562500000 (0'->0: 999998.441406240 0->1: 999998.343750000 )
1 : 0x0000000eaddeb9a9 = 246275769.660156240 (1'->1: 999998.441406240 1->0: 0.097656250 )
1 : 0x0000000ebd20f81d = 247275768.113281250 (1'->1: 999998.453125000 1->0: 999998.550781240 )
0 : 0x0000000ebd20f801 = 247275768.003906250 (0'->0: 999998.441406240 0->1: -0.109375000 )
1 : 0x0000000ecc633690 = 248275766.562500000 (1'->1: 999998.449218760 1->0: 999998.558593760 )
0 : 0x0000000ecc63367a = 248275766.476562500 (0'->0: 999998.472656240 0->1: -0.085937500 )
```

**Note**: It's important to note that the micro-second counter is derived from the Pico's (pretty crappy) 12MHz XTAL, which will have an offset and temperature stability issues. There are measures that the user can take to improve this XTAL with heat-sink/stabilization, replace with TCXO, or remove altogether and 'plumb' a decent clock reference...

The script also includes an example 1PPS output, which can be used to test the script (connect GPIO13 to GPIO14/GPIO15). The `pio_fake_pps()` function can be altered to output a short burst of triggers.
