import React from "react";
import { IconChevronLeft, IconChevronRight, IconRefresh } from "@tabler/icons-react";
import { fetchWalletActivity } from "../../api/wallet.ts";
import { Page } from "../../components/ui/PageHeader.tsx";
import { Card, Table } from "../../components/ui/Card.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { AsyncView } from "../../components/ui/AsyncView.tsx";
import { EmptyState, ErrorState, LoadingState } from "../../components/ui/States.tsx";
import { Badge, type BadgeTone } from "../../components/ui/StatusBadge.tsx";
import { IdentifierText } from "../../components/ui/IdentifierText.tsx";
import { useAsync } from "../../lib/useAsync.ts";
import { formatDateTime, humanize } from "../../lib/format.ts";
import { useHolderWallet } from "./useHolderWallet.ts";

const PAGE_SIZE = 25;

function eventTone(eventType: string): BadgeTone {
  const upper = eventType.toUpperCase();
  if (upper.includes("REVOK") || upper.includes("REJECT") || upper.includes("FAIL") || upper.includes("COMPROMIS")) return "danger";
  if (upper.includes("SUSPEND")) return "warning";
  if (upper.includes("ISSU") || upper.includes("VERIF") || upper.includes("APPROV") || upper.includes("CREAT")) return "success";
  return "info";
}

export const ActivityHistoryPage: React.FC = () => {
  const wallet = useHolderWallet();
  const walletId = wallet.status === "success" ? wallet.data.walletId : null;
  const [offset, setOffset] = React.useState(0);
  const activity = useAsync(
    (signal) => (walletId ? fetchWalletActivity(walletId, { limit: PAGE_SIZE, offset, signal }) : new Promise<never>(() => undefined)),
    [walletId, offset],
  );

  return (
    <Page
      eyebrow="Holder wallet"
      title="Activity"
      description="Privacy-minimized activity log for your wallet. Raw credential claims and private key material are omitted by the server."
      breadcrumbs={[{ label: "Wallet", to: "/wallet" }, { label: "Activity" }]}
      actions={walletId ? <Button variant="secondary" onClick={activity.reload} icon={<IconRefresh aria-hidden="true" />}>Refresh</Button> : undefined}
    >
      {wallet.status === "loading" && <div className="card"><LoadingState label="Opening your wallet" /></div>}
      {wallet.status === "error" && <div className="card"><ErrorState error={wallet.error} title="Your wallet could not be opened" onRetry={wallet.reload} /></div>}

      {wallet.status === "success" && (
        <Card
          title="Wallet activity"
          flush
          footer={activity.status === "success" && (offset > 0 || activity.data.hasMore) ? (
            <div className="d-flex align-items-center justify-content-between gap-2">
              <span className="small text-secondary">
                Showing {offset + 1}–{offset + activity.data.items.length}
              </span>
              <div className="btn-list">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
                  icon={<IconChevronLeft aria-hidden="true" />}
                >
                  Previous
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!activity.data.hasMore}
                  onClick={() => setOffset((value) => value + PAGE_SIZE)}
                  icon={<IconChevronRight aria-hidden="true" />}
                >
                  Next
                </Button>
              </div>
            </div>
          ) : undefined}
        >
          <AsyncView state={activity} onRetry={activity.reload} loadingLabel="Loading wallet activity">
            {(data) => data.items.length === 0 ? (
              <EmptyState
                title="No activity recorded yet"
                description="Wallet creation, credential issuance, consent, and presentation events appear here."
              />
            ) : (
              <Table caption="Activity events for this holder wallet">
                <thead>
                  <tr>
                    <th scope="col">Event</th>
                    <th scope="col">Subject</th>
                    <th scope="col">Correlation ID</th>
                    <th scope="col">Recorded</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((item) => (
                    <tr key={item.eventId}>
                      <th scope="row" className="fw-medium">
                        <Badge tone={eventTone(item.eventType)}>{humanize(item.eventType)}</Badge>
                      </th>
                      <td data-label="Subject"><IdentifierText value={item.subjectId} label="subject ID" /></td>
                      <td data-label="Correlation ID">
                        {item.correlationId ? <IdentifierText value={item.correlationId} label="correlation ID" /> : <span className="text-secondary">—</span>}
                      </td>
                      <td data-label="Recorded">{formatDateTime(item.createdAt)}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </AsyncView>
        </Card>
      )}
    </Page>
  );
};
