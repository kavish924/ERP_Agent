// Drawn icons, one stroke weight. Decorative: callers supply the text.
type P = { size?: number };

export function CrossMark({ size = 20 }: P) {
    return (
        <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <path d="M4.5 4.5l11 11M15.5 4.5l-11 11" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" fill="none" />
        </svg>
    );
}

export function AlertIcon({ size = 18 }: P) {
    return (
        <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <circle cx="10" cy="10" r="8" stroke="currentColor" strokeWidth="1.8" fill="none" />
            <path d="M10 5.5v5.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            <circle cx="10" cy="14.2" r="1.1" fill="currentColor" />
        </svg>
    );
}

export function UploadIcon({ size = 22 }: P) {
    return (
        <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path
                d="M12 15V4m0 0L7.5 8.5M12 4l4.5 4.5M4 15v3.5A1.5 1.5 0 005.5 20h13a1.5 1.5 0 001.5-1.5V15"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                fill="none"
            />
        </svg>
    );
}
