# timestamper
Pico/Pico2 microPython script to accurate timestamp multiple inputs to &lt;10ns precision.

The script off-loads **all** of the time sensitive actions to a combination of the PIO and DMA peripherals, meaning that any glitch/latency/delay in the CPU timing is NOT critical. The CPU frequency is chosen specifically so that the binary count from the PIO exactly matches as a 'fractional micro-second' value, meaning 256MHz for 7-bits to give 7.8125ns steps, or 512MHZ for 8-bits to give 3.90625ns steps.

Using the PIO FIFOs adds another advantage; in that the timestamps are held until the CPU processes them. The script configures the RX FIFO to be 4 'deep' and the fast PIO counter has a re-trigger time limit of 10 CPU cycles, meaning that it can capture a short burst of triggers. All the PIO blocks are running in parallel so that a trigger on one does not prevent the accurate timestamp of another, although the DMA channel(s) may be constrained - _the 'nudge lock' scheme provides a way to correct a late/slow DMA from the microsecond counter_.

By default the script monitors 3 inputs with 7-bit precision. The RP2350 can also be overclocked to 512MHz to give 8-bit precision, this produces little heat as the CPU is effective idle whilst the script is running.

The script also includes an example 1PPS output, which can be used to test the script (connect GPIO12 to GPIO14/GPIO15). The `pio_fake_pps()` function could be altered to output a short burst of triggers.

# How 'nudge lock' works.

In order to combine the fast PIO count (up-to 3.9ns steps) with the micro-second counter, the PIO must be started with specific timing. For this we use 'GPOUTx' set to 1MHZ, the same as the microsecond clock. When started the phase of 'GPOUTx' is random, so we use a 'Sync' PIO to read the microsecond tick countdown at the instant that 'GPOUTx' goes high - when the phases are matched this value will be maximum value (ie division of 'REF_CLK').

If the phase does not match the 'GPOUTx' clock is 'nudged' (hence the name of the technique) to alter it's phase slightly.

Once 'locked' the 'Sync' PIO uses this instant to synchronize the (multiple) fast PIO counter(s) via an intra-PIO interrupt. The interrupts are only common within a PIO block, so if we are using more than 3 input triggers, we need to duplicate the sync mechanism in the additional PIO block.

Once 'synchronized' every trigger asserts it's fast time-stamp via a `push()` which in turn causes the DMA to read the micro-second counter and write it to the 'Relay' PIO. The micro-second value is combined with the fast PIO counter (up-to 3.9ns steps) to form the 'blended' timestamp value. This value is aligned with the response from `ticks_us()`, so can be programmatically used/compared. The `ticks_us()` value wraps every 1073s (ie at 30-bits), so we impose a similar restriction on our 'blended' timestamp value.

**Update** I have implemented the new DMA technique (see #3) which directly monitors the Trigger's PIO `push()` and does not need the 'Sync' PIO to be reconfigured (once synchronization is done). This also increases the maximum number of Trigger Inputs to 4 on the RP2040 (although I have only implemented 3x in the `timestamper.py` script), but removes the ability to use 'JOIN_RX' FIFOs - so we only have depth of 4 samples before overflowing.

![Functional Block Diagram](https://github.com/mungewell/timestamper/blob/main/nudge_lock.png)


# Time Stamping Example

Here I used the script to timestamp the 'fake' 1PPS signal:
```
MPY: soft reboot
Running on RP2350
CPU Freq: 256000000
Setting up StateMachines
Setting up SYNC
Setting up DMA
Ready to nudge-lock to 1us Tick
Nudge-Lock Fail
Ready to nudge-lock to 1us Tick
Nudge-Lock Success
Starting Trigger StateMachines, confirm sync'ed to 1us tick
Shutdown Sync SM
Enabling Fake PPS output
Go...
1 : 0x139e1c8200 = 658258180 ( )
1 : 0x13a5bbcb80 = 659257239 ( 1'->1: 999059 )
1 : 0x13ad5ceb80 = 660257239 ( 1'->1: 1000000 )
1 : 0x13b4fe0b80 = 661257239 ( 1'->1: 1000000 )
1 : 0x13bc9f2b80 = 662257239 ( 1'->1: 1000000 )
1 : 0x13c4404b80 = 663257239 ( 1'->1: 1000000 )
1 : 0x13cbe16b80 = 664257239 ( 1'->1: 1000000 )
1 : 0x13d3828bdf = 665257239.742187500 ( 1'->1: 1000000.742187500 )
1 : 0x13db23abdf = 666257239.742187500 ( 1'->1: 1000000.000000000 )
1 : 0x13e2c4cbdf = 667257239.742187500 ( 1'->1: 1000000.000000000 )
1 : 0x13ea65ebdf = 668257239.742187500 ( 1'->1: 1000000.000000000 )
1 : 0x13f2070bdf = 669257239.742187500 ( 1'->1: 1000000.000000000 )
1 : 0x13f9a82bdf = 670257239.742187500 ( 1'->1: 1000000.000000000 )
1 : 0x1401494bdf = 671257239.742187500 ( 1'->1: 1000000.000000000 )
```
After start-up the script takes a couple of attempts to sync to 1us tick, and then reads the timestamps of the '1' input. The first 8x are used to confirm correlation between micro-second counter and the fast PIO counter, then it reports the fractional part of the timestamp.

Note: We can jumper the same signal to __both__ Trigger-0 and Trigger-1 and using the 'INVERT' function of Trigger-1 we can measure the timing of the falling edge, thus be able to calculate the pulse width (or duty factor) of the waveform. 

# Counter Example

I have also included a 'COUNTER_MODE' in the `timestamper.py` script; when enabled the script adjusts the timing of the 1PPS output and uses this to input to perform a gating operation on the other 'trigger' inputs. The number of occurrences of 'trigger-0' during the 'open gate' are counted by another PIO StateMachine, and this is reported after the gate has closed.

In addition we can __still__ collect the time-stamps of the triggers. At present the script just uses the FIFOs to buffer, which will collect/hold 4x values for each trigger.

After the gate has closed these values are read/processed to estimate the Freq and Duty. A more complex script could read/store all the time-stamps during the period when the gate was open, enabling post-processing to average the data to give a more accurate reading.

Example output
```
Counter 1001 (1.000000 s)
Frequency = 1001.000000 Hz
0 : 0x036678028e = 57047042.554687500
0 : 0x03667ab0e8 = 57047728.906250000
0 : 0x03667e98e8 = 57048728.906250000
0 : 0x03668280e8 = 57049728.906250000
1 : 0x036678bce8 = 57047228.906250000
1 : 0x03667ca4e8 = 57048228.906250000
1 : 0x0366808ce8 = 57049228.906250000
1 : 0x03668474e8 = 57050228.906250000
Freq: 1000.0
Duty: 0.5
```

**Note**: It's important to note that the micro-second counter is derived from the Pico's (pretty crappy) 12MHz XTAL, which will have an offset and temperature stability issues. There are measures that the user can take to improve this XTAL with heat-sink/stabilization, replace with TCXO, or remove altogether and 'plumb' a decent clock reference...


