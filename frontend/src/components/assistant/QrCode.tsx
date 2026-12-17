"use client";

import { useMemo } from "react";
import qrcode from "qrcode-generator";

/** A QR code drawn in the browser (nothing leaves the device). Always dark on white: that is what cameras read best. */
export default function QrCode({ value, size = 216, className }: { value: string; size?: number; className?: string }) {
  const drawing = useMemo(() => {
    try {
      const code = qrcode(0, "M");
      code.addData(value);
      code.make();
      const count = code.getModuleCount();
      let path = "";
      for (let row = 0; row < count; row++) {
        for (let col = 0; col < count; col++) {
          if (code.isDark(row, col)) path += `M${col + 4} ${row + 4}h1v1h-1z`;
        }
      }
      return { path, box: count + 8 }; // four quiet modules on every side
    } catch {
      return null; // more text than a QR code holds
    }
  }, [value]);

  if (!drawing) return null;
  return (
    <svg
      role="img"
      aria-label="QR code to pair a phone"
      data-testid="pair-qr"
      width={size}
      height={size}
      viewBox={`0 0 ${drawing.box} ${drawing.box}`}
      shapeRendering="crispEdges"
      className={className}
    >
      <rect width={drawing.box} height={drawing.box} fill="#fff" />
      <path d={drawing.path} fill="#06080e" />
    </svg>
  );
}
