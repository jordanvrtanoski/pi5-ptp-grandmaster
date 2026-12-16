#!/usr/bin/env python3
"""Run before gpsd. A u-blox receiver can come up with its serial output switched off: it still
sends pulses, but no data, which looks like a broken wire. Switch the output on (9600 baud)."""
import os,select,struct,termios,time
D="/dev/ttyAMA0"
def fr(c,i,p=b""):
    b=bytes([c,i])+struct.pack("<H",len(p))+p; x=y=0
    for v in b: x=(x+v)&255; y=(y+x)&255
    return b"\xb5\x62"+b+bytes([x,y])
def main():
    fd=os.open(D,os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK); a=termios.tcgetattr(fd)
    a[0]=a[1]=a[3]=0; a[2]=termios.CS8|termios.CREAD|termios.CLOCAL
    def heard(s):
        n=0; e=time.monotonic()+s
        while time.monotonic()<e and n<20:
            if select.select([fd],[],[],.1)[0]: n+=len(os.read(fd,4096))
        return n>=20
    def baud(b): a[4]=a[5]=b; termios.tcsetattr(fd,termios.TCSADRAIN,a)
    baud(termios.B9600); termios.tcflush(fd,termios.TCIFLUSH)
    if heard(2.5): print("receiver is sending"); return
    port=fr(6,0,struct.pack("<BBHIIHHHH",1,0,0,0x8D0,9600,7,3,0,0))
    for b in (termios.B9600,termios.B38400,termios.B115200,termios.B57600,termios.B19200,termios.B4800):
        baud(b); os.write(fd,b"\xff"*8+port); termios.tcdrain(fd); time.sleep(.1); baud(termios.B9600); termios.tcflush(fd,termios.TCIFLUSH)
        if heard(2.5): print("receiver was silent, serial output switched on"); return
    print("receiver is silent and does not react")
if __name__=="__main__":
    try: main()
    except OSError as e: print("cannot use %s: %s"%(D,e))
