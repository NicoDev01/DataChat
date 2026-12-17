import { Info } from "lucide-react";
import type { ResultInsights } from "../types";

export function Findings({ data }: { data?: ResultInsights }) {
  if (!data) return null;
  return <>
    {data.cards.length > 0 && <dl className="findings">
      {data.cards.map(card => <div key={card.label}>
        <dt>{card.label}</dt>
        <dd>{card.value}</dd>
        <dd>{card.context}</dd>
      </div>)}
    </dl>}
    {data.notes.map(note => <p className="finding-note" key={note}><Info aria-hidden size={15} />{note}</p>)}
  </>;
}
