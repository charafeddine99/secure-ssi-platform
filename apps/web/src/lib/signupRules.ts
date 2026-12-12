/**
 * Holder sign-up rules, the same ones identity-service applies (app/domain/display_name_policy.py and
 * app/domain/password_policy.py). The server checks again; these only give the answer before a round trip.
 * No composition rules: length, a short common-password list, not repetitive, not the e-mail name.
 */

export const NAME_MIN = 2;
export const NAME_MAX = 200;
export const PASSWORD_MIN = 15;
export const PASSWORD_MAX = 1024;
const BLOCKED_FRAGMENTS = [
  "password", "passw0rd", "qwerty", "123456", "111111", "letmein", "welcome",
  "iloveyou", "admin", "secure-ssi", "securessi",
];
// C0/C1 control characters and bidirectional overrides: they can make a name display as another one.
function unusableNameCharacter(character: string): boolean {
  const code = character.codePointAt(0) ?? 0;
  return code <= 0x1f || (code >= 0x7f && code <= 0x9f) || (code >= 0x202a && code <= 0x202e) || (code >= 0x2066 && code <= 0x2069);
}
const EMAIL = /^[^\s@]{1,64}@[^\s@]{1,189}\.[^\s@]{2,}$/;

/** Characters as the server counts them (code points, not UTF-16 units). */
export const characterCount = (value: string): number => [...value].length;

export function nameProblem(value: string): string | null {
  const name = value.trim();
  const length = characterCount(name);
  if (length < NAME_MIN) return `Enter your name (${NAME_MIN} to ${NAME_MAX} characters).`;
  if (length > NAME_MAX) return `Use at most ${NAME_MAX} characters for your name.`;
  if ([...name].some(unusableNameCharacter)) return "Your name contains a character that cannot be used.";
  return null;
}

export function emailProblem(value: string): string | null {
  const email = value.trim();
  return email.length <= 254 && EMAIL.test(email) ? null : "Enter a valid e-mail address.";
}

export function passwordProblem(password: string, email: string): string | null {
  const length = characterCount(password);
  if (length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters (${length}/${PASSWORD_MIN} so far).`;
  if (length > PASSWORD_MAX) return "This password is too long.";
  const lowered = password.toLowerCase();
  if (new Set(lowered).size < 5) return "This password is too repetitive.";
  const localPart = email.trim().toLowerCase().split("@")[0] ?? "";
  if (localPart.length >= 4 && lowered.includes(localPart)) return "Do not use your account name in the password.";
  if (BLOCKED_FRAGMENTS.some((fragment) => lowered.includes(fragment))) return "This password is too common.";
  return null;
}

export function confirmationProblem(password: string, confirmation: string): string | null {
  return confirmation === password ? null : "The two passwords are different.";
}

export type PasswordStrength = "too-short" | "refused" | "acceptable" | "strong";

/** A length-based indicator only; it does not estimate how guessable a password is. */
export function passwordStrength(password: string, email: string): PasswordStrength {
  if (characterCount(password) < PASSWORD_MIN) return "too-short";
  if (passwordProblem(password, email)) return "refused";
  return characterCount(password) >= 20 ? "strong" : "acceptable";
}
