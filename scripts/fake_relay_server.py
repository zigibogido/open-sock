#!/usr/bin/env python3
"""Minimal fake PPCS/P2P relay server.

Goal: let the base complete its relay-registration handshake against a
server we control instead of Eufy's real AWS relays, so a base can be
brought up with a fully fabricated DID/p2p_license and zero contact with
Eufy's infrastructure at all (not even the one-time real-DID bootstrap
this project has relied on so far).

Context (see docs/findings.md, 2026-12-02 entries):
- hub_daemon.elf's own code does zero local validation of DID/license
  fields -- it blindly copies whatever the cloud gave it into a struct
  and hands registration off to an external, unavailable PPCS SDK
  library (PPCS_Read et al. are PLT stubs with no real implementation
  anywhere in this firmware package).
- Captured the base's own real registration attempt with a fabricated
  DID (work/ble-relay/listener5.pcap): it sends `f1 00 00 00` (ping) to
  all 3 known relay IPs on UDP/32100, then `f1 12 00 2c <44B, opaque>`
  (the device-role registration message -- NOT the app/client's `f1 26`,
  which is plaintext ASCII; this one looks encrypted). The real relays
  NEVER reply to either message for a fabricated DID -- total silence,
  not an active rejection.
- Separately captured a real app-side session end-to-end
  (work/loose/PCAPdroid_22_Nov_16_41_32.pcap) which DOES show a real
  `f1 00` -> `f1 01 0010<16B>` ack exchange. That's the one piece of
  real ack shape we have, so it's reused here as the first guess for
  acking `f1 12` too (same ack type, no other candidate pattern exists
  in any capture on file). This WILL need adjusting once tested live --
  log everything unrecognized so the next guess can be shaped by what
  the base actually asks for next.

Usage:
    python3 fake_relay_server.py [--port 32100] [--bind 0.0.0.0]

Pair this with an iptables DNAT rule on whatever host sits between the
base and the internet (the hotspot-AP box used for earlier as_domain/
MITM work), redirecting UDP port 32100 traffic destined for the 3 known
relay IPs to this server's host:port, e.g.:

    iptables -t nat -A OUTPUT -p udp --dport 32100 \
        -d 18.211.176.129,3.13.12.246,184.72.36.250 \
        -j DNAT --to-destination <this-host>:32100

Never embeds or logs real captured session bytes -- every reply is
built fresh from a minimal, documented structure.
"""
import argparse
import os
import socket
import struct
import time

MSG_PING = 0x00        # f1 00 00 00 -- discovery/liveness probe
MSG_PING_ACK = 0x01     # f1 01 00 10 <16B> -- generic ack, reused for both
MSG_DEVICE_REG = 0x12   # f1 12 00 2c <44B, opaque/encrypted> -- device registers itself
MSG_CLIENT_HELLO = 0x26 # f1 26 -- client-role register (not used by a device, logged if seen)


def build_header(msg_type: int, payload: bytes) -> bytes:
    return bytes([0xF1, msg_type]) + struct.pack('>H', len(payload)) + payload


def build_ping_ack() -> bytes:
    # Real shape from a captured client f1_00 -> f1_01 exchange: 16 bytes,
    # [2B seq][4B nonce-ish][rest zero]. Content doesn't matter to a
    # client that's just checking "is anyone there" -- only the shape does.
    seq = int(time.time()) & 0xFFFF
    nonce = os.urandom(4)
    body = struct.pack('>H', seq) + nonce + b'\x00' * 10
    return build_header(MSG_PING_ACK, body)


def build_device_reg_ack() -> bytes:
    # UNVERIFIED GUESS: reuse the only real ack shape on file (f1_01).
    # No capture anywhere shows a real ack to f1_12 -- the real relays
    # never replied to it at all for a fabricated DID. If a live test
    # shows the base wants something else next, change this first.
    return build_ping_ack()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=32100)
    ap.add_argument('--bind', default='0.0.0.0')
    args = ap.parse_args()

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((args.bind, args.port))
    print(f'[*] fake relay listening on {args.bind}:{args.port}')

    while True:
        data, addr = s.recvfrom(4096)
        if len(data) < 4 or data[0] != 0xF1:
            print(f'[?] non-PPCS packet from {addr}, len={len(data)}: {data.hex()}')
            continue
        msg_type = data[1]
        decl_len = struct.unpack('>H', data[2:4])[0]
        payload = data[4:]
        print(f'[<] {addr} type=0x{msg_type:02x} decl_len={decl_len} actual_len={len(payload)} payload={payload.hex()}')

        if msg_type == MSG_PING:
            reply = build_ping_ack()
            s.sendto(reply, addr)
            print(f'[>] {addr} sent PING_ACK {reply.hex()}')
        elif msg_type == MSG_DEVICE_REG:
            reply = build_device_reg_ack()
            s.sendto(reply, addr)
            print(f'[>] {addr} sent DEVICE_REG_ACK (guessed shape) {reply.hex()}')
        else:
            print(f'[!] unhandled msg_type 0x{msg_type:02x} from {addr} -- no reply sent, extend the server once we know what this should get back')


if __name__ == '__main__':
    main()
