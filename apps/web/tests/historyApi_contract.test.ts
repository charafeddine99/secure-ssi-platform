import { fetchWalletActivity, listOid4vpSessions } from "../src/services/api.ts";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

async function runTests(): Promise<void> {
  const previousFetch = globalThis.fetch;
  const previousLocalStorage = globalThis.localStorage;
  const calls: Array<{ url: string; init?: RequestInit }> = [];

  globalThis.localStorage = {
    getItem: (key: string) => (key === "ssi_session_active" ? "1" : null),
    setItem: () => undefined,
    removeItem: () => undefined,
    clear: () => undefined,
    key: () => null,
    length: 0,
  };

  let failStatus = 0;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (failStatus) {
      return new Response(JSON.stringify({ detail: "Unavailable" }), {
        status: failStatus,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.includes("/api/v1/oid4vp/requests?")) {
      return new Response(
        JSON.stringify({
          items: [
            {
              sessionId: "session_hist_001",
              purpose: "Verify student status",
              requestedFields: ["affiliation"],
              dcqlQuery: {},
              nonce: "nonce_1",
              status: "VERIFIED",
              consentStatus: "GRANTED",
              verifierDid: "did:web:verifier.example",
              clientId: "http://127.0.0.1:8001/verifier",
              deepLinkUri: "openid4vp://?state=session_hist_001",
              qrPayload: "openid4vp://?state=session_hist_001",
              expiresAt: "2026-12-04T03:00:00Z",
              verificationResult: {
                credentialValid: true,
                issuerTrusted: true,
                signatureValid: true,
                holderBindingValid: true,
                expirationValid: true,
                revocationStatusClear: true,
                challengeValid: true,
                aiRiskLevel: "LOW",
                blockchainAnchored: false,
                finalPolicyResult: "ACCEPTED",
                details: {},
              },
              disclosedClaims: { affiliation: "student" },
            },
          ],
          limit: 20,
          offset: 0,
          hasMore: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.includes("/activity?")) {
      return new Response(
        JSON.stringify({
          walletId: "wallet_local_holder_001",
          items: [
            {
              eventId: "evt_001",
              eventType: "WALLET_CREATED",
              subjectId: "wallet_local_holder_001",
              correlationId: "corr_001",
              createdAt: "2026-12-04T01:00:00Z",
            },
          ],
          limit: 25,
          offset: 0,
          hasMore: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response("not found", { status: 404 });
  }) as typeof globalThis.fetch;

  try {
    const history = await listOid4vpSessions({ limit: 20, offset: 0 });
    assert(calls[0]?.url === "/api/v1/oid4vp/requests?limit=20&offset=0", "verifier history calls owner-scoped requests route");
    assert(history.items.length === 1 && history.hasMore === true, "verifier history parses items and pagination");
    assert(history.items[0]?.verificationResult?.finalPolicyResult === "ACCEPTED", "verifier history normalizes verification result");

    const activity = await fetchWalletActivity("wallet_local_holder_001", { limit: 25, offset: 0 });
    assert(calls[1]?.url === "/api/v1/identity/wallets/wallet_local_holder_001/activity?limit=25&offset=0", "wallet activity targets owned wallet endpoint");
    assert(activity.walletId === "wallet_local_holder_001" && activity.items.length === 1, "wallet activity parses event list");
    assert(activity.items[0]?.eventType === "WALLET_CREATED", "wallet activity preserves event type");

    failStatus = 503;
    let verifierFailedClosed = false;
    try {
      await listOid4vpSessions();
    } catch {
      verifierFailedClosed = true;
    }
    assert(verifierFailedClosed, "verifier history fails closed on backend error instead of returning empty");

    let walletFailedClosed = false;
    try {
      await fetchWalletActivity("wallet_local_holder_001");
    } catch {
      walletFailedClosed = true;
    }
    assert(walletFailedClosed, "wallet activity fails closed on backend error instead of returning empty");

    console.log("History & activity API contract checks passed (8 assertions).");
  } finally {
    globalThis.fetch = previousFetch;
    globalThis.localStorage = previousLocalStorage;
  }
}

void runTests();
