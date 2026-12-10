import request from '../api/request'

export interface ImageResource {
  src: string
  release: () => void
}

export function isPrivatePhotoUrl(src: string): boolean {
  try {
    const url = new URL(src, window.location.origin)
    return url.origin === window.location.origin && url.pathname.startsWith('/api/photos/')
  } catch {
    return false
  }
}

function getPrivatePhotoRequestPath(src: string): string {
  const url = new URL(src, window.location.origin)
  return `${url.pathname.slice('/api'.length)}${url.search}`
}

export async function acquireImageResource(src: string, signal?: AbortSignal): Promise<ImageResource> {
  if (!isPrivatePhotoUrl(src)) {
    return { src, release: () => undefined }
  }

  const response = await request.get<Blob>(getPrivatePhotoRequestPath(src), {
    responseType: 'blob',
    signal,
    // 高分辨率原图可能达 10~25MB，放宽超时避免低带宽 VPS 在 30s 被误判超时显示破图
    timeout: 120000,
    // 批量图片加载失败由调用方（照片墙/地图标记）自行汇总提示，
    // 不在拦截器里逐请求弹 toast
    meta: { silent: true },
  })
  const objectUrl = URL.createObjectURL(response.data)
  let released = false

  return {
    src: objectUrl,
    release: () => {
      if (released) return
      released = true
      URL.revokeObjectURL(objectUrl)
    },
  }
}

/** 静默预热相邻高清预览图进浏览器私有 HTTP 缓存（不创建 ObjectURL，零内存泄漏） */
export async function prefetchAuthenticatedImage(src: string, signal?: AbortSignal): Promise<void> {
  if (!src || !isPrivatePhotoUrl(src)) return
  try {
    await request.get<Blob>(getPrivatePhotoRequestPath(src), {
      responseType: 'blob',
      signal,
      timeout: 60000,
      meta: { silent: true },
    })
  } catch {
    // 预加载失败静默忽略，不影响主图展示
  }
}

/** 带鉴权流式下载原图或原始视频，保留原始文件名且不限制下载超时 */
export async function downloadAuthenticatedFile(src: string, fileName: string): Promise<void> {
  const safeName = (fileName || 'download').trim() || 'download'
  if (!isPrivatePhotoUrl(src)) {
    const link = document.createElement('a')
    link.href = src
    link.download = safeName
    link.rel = 'noopener'
    document.body.appendChild(link)
    link.click()
    link.remove()
    return
  }

  const response = await request.get<Blob>(getPrivatePhotoRequestPath(src), {
    responseType: 'blob',
    timeout: 0,
    meta: { silent: true },
  })
  const objectUrl = URL.createObjectURL(response.data)
  try {
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = safeName
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    // 延迟释放避免部分浏览器尚未接管下载流就被回收
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
  }
}
