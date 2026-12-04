import { submitOid4vpDirectPost } from "../src/services/api.ts";

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

async function runTests(): Promise<void> {
  const previousFetch = globalThis.fetch;
  const previousLocalStorage = globalThis.localStorage;
  const calls: Array<{ url: string; init?: RequestInit }> = [];

  globalThis.localStorage = {
    getItem: (key: string) => (key === "ssi_session_active" ? "1" : key === "token" ? "should-not-be-sent" : null),
    setItem: () => undefined,
    removeItem: () => undefined,
    clear: () => undefined,
    key: () => null,
    length: 0,
  };

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return new Response(
      JSON.stringify({
        status: "PROCESSED",
        result: {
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
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as typeof globalThis.fetch;

  try {
    const vpToken = {
      "@context": ["https://www.w3.org/ns/credentials/v2"],
      type: ["VerifiablePresentation"],
      verifiableCredential: [{ id: "urn:uuid:test-vc-1" }],
    };
    const disclosedClaims = { affiliation: "student", programCode: "SYN-CS-301" };

    const response = await submitOid4vpDirectPost({
      sessionId: "session_direct_post_001",
      vpToken,
      disclosedClaims,
    });

    assert(calls.length === 1, "direct post performs a single HTTP request");
    const call = calls[0];
    const headers = new Headers(call?.init?.headers);
    const contentType = headers.get("Content-Type") ?? "";

    assert(call?.url.endsWith("/api/v1/oid4vp/response"), "direct post targets /api/v1/oid4vp/response");
    assert(call?.init?.method === "POST", "direct post uses HTTP POST");
    assert(
      contentType.toLowerCase().startsWith("application/x-www-form-urlencoded"),
      `direct post uses application/x-www-form-urlencoded (got: ${contentType})`,
    );
    assert(!headers.has("Authorization"), "direct post does not send an Authorization header");
    assert(!headers.has("X-SSI-Client"), "direct post omits non-simple X-SSI-Client header");
    assert(call?.init?.credentials === "omit", "direct post omits browser cookies to stay unauthenticated");
    assert(call?.init?.body instanceof URLSearchParams, "direct post encodes payload as URLSearchParams");

    const params = call.init.body as URLSearchParams;
    assert(params.get("state") === "session_direct_post_001", "direct post encodes sessionId as state");
    assert(
      JSON.stringify(JSON.parse(params.get("vp_token") ?? "null")) === JSON.stringify(vpToken),
      "direct post encodes vp_token as JSON string inside form body",
    );
    assert(
      JSON.stringify(JSON.parse(params.get("disclosed_claims") ?? "null")) === JSON.stringify(disclosedClaims),
      "direct post encodes disclosed_claims when provided",
    );
    assert(response.status === "PROCESSED" && response.result?.finalPolicyResult === "ACCEPTED", "direct post parses authoritative verifier result");

    // Also verify empty disclosedClaims omits disclosed_claims form parameter cleanly.
    await submitOid4vpDirectPost({
      sessionId: "session_direct_post_002",
      vpToken,
      disclosedClaims: {},
    });
    const secondParams = calls[1]?.init?.body as URLSearchParams;
    assert(secondParams.get("state") === "session_direct_post_002", "second direct post sends state");
    assert(!secondParams.has("disclosed_claims"), "empty disclosedClaims is omitted from form body");

    console.log("OID4VP Direct Post contract checks passed (13 assertions).");
  } finally {
    globalThis.fetch = previousFetch;
    globalThis.localStorage = previousLocalStorage;
  }
}

void runTests();
