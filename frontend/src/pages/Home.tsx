import { useEffect, useState } from 'react'
import CreateTargetForm from '../components/CreateTargetForm'
import TargetList from '../components/TargetList'
import { targetIdFromPath, targetPath, usePath } from '../hooks/usePath'
import TargetWorkspace from './TargetWorkspace'

type HomeProps = {
  email: string | undefined
  accessToken: string
  busy: boolean
  onLogout: () => void
}

export default function Home({ email, accessToken, busy, onLogout }: HomeProps) {
  const [refreshKey, setRefreshKey] = useState(0)
  // S3-005: confirms a deletion on the list the user is returned to.
  const [notice, setNotice] = useState('')
  const { path, navigate } = usePath()
  const targetId = targetIdFromPath(path)

  function openTarget(id: string) {
    setNotice('')
    navigate(targetPath(id))
  }

  useEffect(() => {
    if (!targetId) document.title = 'Your targets | ReviewLens AI'
  }, [targetId])

  return (
    <section aria-labelledby="home-heading">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 id="home-heading" className="text-xl font-medium">
            Welcome to ReviewLens AI
          </h2>
          <p className="mt-1 break-words text-sm text-slate-600">Signed in as {email}</p>
        </div>
        <button
          className="rounded border border-slate-400 px-4 py-2 hover:bg-slate-100"
          onClick={onLogout}
          disabled={busy}
        >
          Log out
        </button>
      </div>
      {targetId ? (
        <TargetWorkspace
          key={targetId}
          accessToken={accessToken}
          targetId={targetId}
          onBack={() => navigate('/')}
          onSwitch={(id) => navigate(targetPath(id))}
          onRenamed={() => setRefreshKey((n) => n + 1)}
          onSaveAs={(id) => {
            setRefreshKey((n) => n + 1)
            navigate(targetPath(id))
          }}
          onDeleted={(name) => {
            setRefreshKey((n) => n + 1)
            setNotice(`Deleted “${name}”.`)
            navigate('/')
          }}
        />
      ) : (
        <div className="mx-auto mt-2 max-w-xl">
          {notice && (
            <p
              role="status"
              className="mt-6 rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-800"
            >
              {notice}
            </p>
          )}
          <TargetList accessToken={accessToken} refreshKey={refreshKey} onOpen={openTarget} />
          <CreateTargetForm
            accessToken={accessToken}
            onCreated={() => {
              setNotice('')
              setRefreshKey((n) => n + 1)
            }}
            onOpen={openTarget}
          />
        </div>
      )}
    </section>
  )
}
