/** Companies, one under the other, each with its facts as label and text. */
export function CompanyList({
  companies,
}: {
  companies: {
    name: string;
    /** Whom it gets the text from, as a phrase that follows the name. */
    from: string | null;
    facts: [string, string][];
  }[];
}) {
  return (
    <ul className="border-border divide-border divide-y rounded-lg border">
      {companies.map(({ name, from, facts }, index) => (
        <li key={index} className="space-y-1 p-3">
          <p>
            <bdi className="font-semibold">{name}</bdi>
            {from !== null && (
              <span className="text-muted-foreground"> {from}</span>
            )}
          </p>
          <dl className="grid grid-cols-[fit-content(45%)_minmax(0,1fr)] gap-x-3 gap-y-1">
            {facts.map(([label, text]) => (
              <div key={label} className="contents">
                <dt className="text-muted-foreground">{label}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        </li>
      ))}
    </ul>
  );
}
