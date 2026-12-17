"use client";

import { Suspense } from "react";
import { ReactFlowProvider } from "@xyflow/react";

export default function Layout({ children }: { children: React.ReactNode }) {
    // Suspense: the editor reads ?id= from the address to open a workflow by link.
    return (
        <ReactFlowProvider>
            <Suspense fallback={null}>{children}</Suspense>
        </ReactFlowProvider>
    )
}
