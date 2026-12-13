const copy = document.querySelector('#copy')
copy.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(copy.dataset.url)
    copy.textContent = 'Copied'
    setTimeout(() => { copy.textContent = 'Copy with fingerprint' }, 2500)
  } catch {
    window.prompt('Copy the signed repository address', copy.dataset.url)
  }
})

async function prepare(button, start, attempts = 0) {
  const item = button.closest('article')
  const status = item.querySelector('.status')
  const path = '/api/v1/apps/' + encodeURIComponent(item.dataset.package)
  button.disabled = true
  button.textContent = 'Preparing…'
  try {
    const response = start
      ? await fetch(path + '/prepare', { method: 'POST', headers: { 'X-GoyimStore': 'prepare' } })
      : await fetch(path, { cache: 'no-store' })
    if (!response.ok) throw new Error('Unavailable')
    const data = await response.json()
    if (data.status === 'published') {
      status.textContent = 'Ready. Sync your F-Droid client.'
      const link = document.createElement('a')
      link.className = 'download'
      link.textContent = 'APK ↓'
      link.href = data.url
      button.replaceWith(link)
    } else if (data.status === 'unavailable' || attempts >= 60) {
      throw new Error('Unavailable')
    } else {
      status.textContent = 'Verifying the APK and signing the index…'
      setTimeout(() => prepare(button, false, attempts + 1), 4000)
    }
  } catch {
    status.textContent = 'Could not prepare this release. Try again later.'
    button.disabled = false
    button.textContent = 'Try again'
  }
}

for (const button of document.querySelectorAll('.prepare')) {
  button.addEventListener('click', () => prepare(button, true))
  if (button.dataset.status !== 'available') prepare(button, false)
}
