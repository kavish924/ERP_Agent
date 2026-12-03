import type { Metadata } from "next";
import { Archivo, Reenie_Beanie } from "next/font/google";
import "./globals.css";

const archivo = Archivo({
    variable: "--font-archivo",
    subsets: ["latin"],
    axes: ["wdth"],
    display: "swap",
});

// Handwritten initials on the routing slip.
const hand = Reenie_Beanie({
    variable: "--font-hand",
    subsets: ["latin"],
    weight: "400",
    display: "swap",
});

export const metadata: Metadata = {
    title: "Invoice-to-ERP Agent",
    description:
        "Watch a Gemini agent read an invoice, run its checks and route it to the ERP or to a person, with code re-checking before any write.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
    return (
        <html lang="en" className={`${archivo.variable} ${hand.variable}`}>
            <body>{children}</body>
        </html>
    );
}
