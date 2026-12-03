import { money } from "../lib/api";

export function IdPlate({
    vendor,
    invoice,
    po,
    total,
    sample = false,
}: {
    vendor: string;
    invoice: string;
    po: string | null;
    total: number | null;
    sample?: boolean;
}) {
    return (
        <dl className="plate" aria-label="Invoice">
            <div>
                <dt>Vendor</dt>
                <dd>{vendor}</dd>
            </div>
            <div>
                <dt>Invoice</dt>
                <dd>{invoice}</dd>
            </div>
            <div>
                <dt>PO</dt>
                <dd>{po ?? "None"}</dd>
            </div>
            <div className="num">
                <dt>{sample ? "Sample total" : "Total"}</dt>
                <dd>{total == null ? "Not read" : money.format(total)}</dd>
            </div>
        </dl>
    );
}
