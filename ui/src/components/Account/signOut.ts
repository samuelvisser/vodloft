import {apiUrl} from '../../lib/api'
import {clearCachedLibrary} from '../../lib/cache'
/** Sign out and reload, so the app starts over at the sign-in page, without the library this browser kept. */
export async function signOut() {
  clearCachedLibrary()
  const base = apiUrl()
  try {
    await fetch(`${base}/auth/logout`, { method: 'POST', credentials: 'include' })
  } catch {
    // Reloading shows whether the session is still there.
  } finally {
    window.location.reload()
  }
}
