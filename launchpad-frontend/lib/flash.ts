// A one-shot success message that survives a full page load (window.location.assign), for
// flows that leave the page before a toast could be seen. Per tab, read once.
const FLASH_KEY = 'launchpad.flash';

export function setFlash(message: string): void {
  try {
    sessionStorage.setItem(FLASH_KEY, message);
  } catch {
    // Storage blocked: the message is lost, the flow itself is unaffected.
  }
}

export function takeFlash(): string | null {
  try {
    const message = sessionStorage.getItem(FLASH_KEY);
    sessionStorage.removeItem(FLASH_KEY);
    return message;
  } catch {
    return null;
  }
}
