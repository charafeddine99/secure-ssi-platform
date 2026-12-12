/**
 * Sign-up proof-of-work in the ALTCHA challenge format (holder plan step 4). The server issues
 * {algorithm, challenge, maxnumber, salt, signature}; the browser finds the number whose SHA-256(salt + number)
 * equals the challenge and returns base64(JSON). It costs a person a second or two and a script that signs up
 * in bulk much more. No third party is involved. The server checks the answer and accepts each one once.
 */

export interface ProofOfWorkChallenge {
  algorithm: string;
  challenge: string;
  maxnumber: number;
  salt: string;
  signature: string;
}

const BATCH = 500;

function hex(buffer: ArrayBuffer): string {
  return Array.from(new Uint8Array(buffer), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function solveProofOfWork(
  challenge: ProofOfWorkChallenge,
  subtle: SubtleCrypto = globalThis.crypto.subtle,
): Promise<string> {
  if (challenge.algorithm !== "SHA-256") throw new Error("Unsupported sign-up check.");
  const encoder = new TextEncoder();
  for (let start = 0; start <= challenge.maxnumber; start += BATCH) {
    const end = Math.min(start + BATCH - 1, challenge.maxnumber);
    const numbers = Array.from({ length: end - start + 1 }, (_, index) => start + index);
    const hashes = await Promise.all(numbers.map((number) => subtle.digest("SHA-256", encoder.encode(`${challenge.salt}${number}`))));
    const found = hashes.findIndex((hash) => hex(hash) === challenge.challenge);
    if (found >= 0) {
      const { algorithm, salt, signature } = challenge;
      const payload = JSON.stringify({ algorithm, challenge: challenge.challenge, number: numbers[found], salt, signature });
      return btoa(payload);
    }
  }
  throw new Error("The sign-up check could not be completed. Reload the page and try again.");
}
