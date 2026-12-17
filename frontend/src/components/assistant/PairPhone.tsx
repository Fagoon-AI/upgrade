"use client";

// Pair a phone: a code that lasts a few minutes, shown as a QR code the
// Upgrade app on the phone scans, and the list of phones already paired.

import React, { useCallback, useEffect, useState } from "react";
import { Loader2, RefreshCw, Smartphone, Trash2 } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { type PairedDevice, type Pairing, createPairing, deleteDevice, getDevices } from "./api";
import QrCode from "./QrCode";

function when(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "never";
  const date = new Date(typeof value === "number" && value < 1e12 ? value * 1000 : value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** The paired phones. Renders nothing on an Upgrade without pairing. */
export function useDevices() {
  const [devices, setDevices] = useState<PairedDevice[] | null | undefined>(undefined);
  const refresh = useCallback(async () => setDevices(await getDevices()), []);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  return { devices, refresh };
}

export function DeviceList({ devices, onChange }: { devices: PairedDevice[]; onChange: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  if (!devices.length) return <div className="text-xs text-muted-foreground">No phone is paired yet.</div>;
  return (
    <ul className="m-0 list-none space-y-1.5 p-0" data-testid="pair-devices">
      {devices.map((device) => (
        <li key={device.id} className="flex items-center gap-3 rounded-xl border border-hairline/10 px-3 py-2">
          <Smartphone className="h-4 w-4 shrink-0 text-glow" />
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm text-foreground">{device.name || "Phone"}</div>
            <div className="truncate text-xs text-muted-foreground">Last seen {when(device.seen ?? device.created)}</div>
          </div>
          <button
            type="button"
            disabled={busy === device.id}
            onClick={async () => {
              setBusy(device.id);
              await deleteDevice(device.id);
              setBusy(null);
              onChange();
            }}
            aria-label={`Remove ${device.name || "this phone"}`}
            className="rounded-md p-1.5 text-muted-foreground transition hover:bg-red-500/10 hover:text-red-500 disabled:opacity-50"
          >
            {busy === device.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
          </button>
        </li>
      ))}
    </ul>
  );
}

export default function PairPhoneDialog({
  open,
  onOpenChange,
  devices,
  onDevicesChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  devices: PairedDevice[];
  onDevicesChange: () => void;
}) {
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [failed, setFailed] = useState(false);
  const [left, setLeft] = useState(0);

  const request = useCallback(async () => {
    setFailed(false);
    setPairing(null);
    const next = await createPairing();
    if (!next) setFailed(true);
    else {
      setPairing(next);
      setLeft(Math.max(0, Math.round(next.expires_in || 300)));
    }
  }, []);

  useEffect(() => {
    if (open) void request();
    else setPairing(null);
  }, [open, request]);

  // Count the code down, and look for the phone arriving while the dialog is open.
  useEffect(() => {
    if (!open || !pairing) return;
    const timer = setInterval(() => {
      setLeft((value) => Math.max(0, value - 1));
    }, 1000);
    const poll = setInterval(onDevicesChange, 4000);
    return () => {
      clearInterval(timer);
      clearInterval(poll);
    };
  }, [open, pairing, onDevicesChange]);

  const expired = !!pairing && left <= 0;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md" data-testid="pair-dialog">
        <DialogHeader>
          <DialogTitle>Pair a phone</DialogTitle>
          <DialogDescription>
            Open the Upgrade app on your phone and scan this code. The phone then talks to the same assistant, on the same network.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col items-center gap-4 py-2">
          <div className="relative rounded-2xl bg-white p-2 shadow-glow">
            {pairing ? (
              <QrCode value={pairing.link} className={expired ? "opacity-15" : undefined} />
            ) : (
              <div className="flex h-[216px] w-[216px] items-center justify-center text-sm text-neutral-500">
                {failed ? "Could not make a code." : <Loader2 className="h-5 w-5 animate-spin" />}
              </div>
            )}
            {expired && <div className="absolute inset-0 flex items-center justify-center text-sm font-medium text-black">This code has expired</div>}
          </div>
          {pairing && (
            <div className="text-center">
              <div className="label-tech">Or type this code</div>
              <div className="tabular mt-1 font-mono text-3xl font-medium tracking-[0.3em] text-foreground" data-testid="pair-code">
                {pairing.code}
              </div>
              <div className="mt-1 text-xs text-muted-foreground">
                {expired ? "Make a new one to continue." : `Good for ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`}
              </div>
              {pairing.addresses.length > 0 && (
                <div className="mt-2 break-all font-mono text-[11px] text-muted-foreground">{pairing.addresses.join(" · ")}</div>
              )}
              {pairing.fingerprint && (
                <details className="mt-2 text-left text-[11px] text-muted-foreground">
                  <summary className="cursor-pointer text-center">Typing it in? Compare this with the phone</summary>
                  <div className="mt-1 break-all text-center font-mono" data-testid="pair-fingerprint">
                    {(pairing.fingerprint.match(/.{1,4}/g) ?? []).join(" ")}
                  </div>
                </details>
              )}
            </div>
          )}
          {(failed || expired) && (
            <button
              type="button"
              onClick={() => void request()}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-hairline/20 px-3 text-sm font-medium text-foreground transition hover:bg-foreground/5"
            >
              <RefreshCw className="h-4 w-4" /> New code
            </button>
          )}
        </div>
        <div className="space-y-2">
          <div className="label-tech">Paired phones</div>
          <DeviceList devices={devices} onChange={onDevicesChange} />
        </div>
      </DialogContent>
    </Dialog>
  );
}
