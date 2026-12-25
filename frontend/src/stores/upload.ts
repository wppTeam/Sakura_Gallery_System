import { defineStore } from 'pinia'
import { ref, computed, reactive, watch } from 'vue'
import { submitPhotoToChallenge } from '../api/challenges'
import { preflightPhoto, uploadPhoto } from '../api/photo'
import type { AigcUploadDeclaration, UploadPreflightResponse } from '../types/photo'
import type { TaxonomyFacet } from '../api/taxonomy'
import {
  applyPreflightSuggestions,
  createMetadata,
  type PhotoMetadataForm,
} from '../utils/uploadMetadata'
import { createPreflightPreview, readCaptureMonth } from '../utils/uploadPreflight'
import { canStartUpload, createPreviewUrl, isAbortError, releasePreviewUrl } from '../utils/uploadLifecycle'

/** 投稿时的 AIGC 声明（法定要求，未选不允许提交） */
export interface AigcDeclarationState {
    declared: boolean | null
    model: string
    provider: string
    prompt: string
    promptPublic: boolean
    sourceWorkId: string
    faceSwap: boolean
    consentConfirmed: boolean
}

function createAigcState(): AigcDeclarationState {
    return {
        declared: null,
        model: '',
        provider: '',
        prompt: '',
        promptPublic: false,
        sourceWorkId: '',
        faceSwap: false,
        consentConfirmed: false,
    }
}

export type PreflightStatus = 'queued' | 'running' | 'completed' | 'failed' | 'skipped'

export interface FileItem {
    file: File
    preview: string | null
    width: number | null
    height: number | null
    status: 'pending' | 'uploading' | 'success' | 'error'
    progress: number
    errorMsg?: string
    photoId?: string
    photoStatus?: string
    challengeSlug?: string
    challengeState?: 'joining' | 'joined' | 'failed'
    challengeMessage?: string
    id: string
    metadata: PhotoMetadataForm
    tags: string[]
    preflightId: string | null
    preflightStatus: PreflightStatus
    captureMonth?: number | null
    preflightResponse: UploadPreflightResponse | null
    preflightError: string | null
}

export const useUploadStore = defineStore('upload', () => {
    const fileList = ref<FileItem[]>([])
    const uploading = ref(false)
    const license = ref<string>('CC-BY-4.0')
    const metadata = ref<PhotoMetadataForm>(createMetadata())
    const aigc = ref<AigcDeclarationState>(createAigcState())
    const preflightQueue: FileItem[] = []
    let preflightActive = 0
    let taxonomyFacets: TaxonomyFacet[] = []
    const preflightControllers = new Map<string, AbortController>()
    const preflightVersions = new Map<string, number>()
    const previewUrls = new Map<string, string>()

    const pendingCount = computed(() => fileList.value.filter(item => item.status === 'pending').length)
    const successCount = computed(() => fileList.value.filter(item => item.status === 'success').length)
    const errorCount = computed(() => fileList.value.filter(item => item.status === 'error').length)
    const preflightBusyCount = computed(() =>
        fileList.value.filter(item =>
            ['queued', 'running'].includes(item.preflightStatus)
            && ['pending', 'error'].includes(item.status),
        ).length,
    )
    const uploadReadyCount = computed(() => fileList.value.filter(canStartUpload).length)

    const aigcConsentRequired = computed(() => {
        return aigc.value.declared === true && (aigc.value.faceSwap || aigc.value.sourceWorkId.trim() !== '')
    })
    const aigcDeclared = computed(() => aigc.value.declared !== null)
    const aigcReady = computed(() => {
        if (aigc.value.declared !== true) return aigc.value.declared === false
        return !aigcConsentRequired.value || aigc.value.consentConfirmed
    })
    const canUpload = computed(() => {
        return uploadReadyCount.value > 0 && !uploading.value && aigcReady.value
    })

    function applyPreflight(item: FileItem) {
        if (!item.preflightResponse) return
        const applied = applyPreflightSuggestions(
            item.metadata,
            item.tags,
            item.preflightResponse,
            taxonomyFacets,
        )
        // 旧草稿可能只保存了 season，不能让预审的 taxonomy 结果覆盖作者已有的选择。
        if (item.metadata.season && item.metadata.classifications.season === undefined) {
            delete applied.metadata.classifications.season
        }
        item.metadata = applied.metadata
        item.tags = applied.tags
    }

    function setTaxonomyFacets(facets: TaxonomyFacet[]) {
        taxonomyFacets = facets
        fileList.value.forEach(item => {
            if (item.preflightStatus === 'completed') applyPreflight(item)
        })
    }

    function nextPreflightTask(item: FileItem): { controller: AbortController; version: number } {
        preflightControllers.get(item.id)?.abort()
        const controller = new AbortController()
        const version = (preflightVersions.get(item.id) || 0) + 1
        preflightVersions.set(item.id, version)
        preflightControllers.set(item.id, controller)
        return { controller, version }
    }

    function isCurrentPreflight(item: FileItem, version: number): boolean {
        return preflightVersions.get(item.id) === version
            && fileList.value.includes(item)
            && item.preflightStatus !== 'skipped'
            && !['uploading', 'success'].includes(item.status)
    }

    function abortPreflight(item: FileItem) {
        preflightVersions.set(item.id, (preflightVersions.get(item.id) || 0) + 1)
        preflightControllers.get(item.id)?.abort()
        preflightControllers.delete(item.id)
        item.preflightStatus = 'skipped'
    }

    function releasePreview(item: FileItem) {
        const url = previewUrls.get(item.id)
        if (url) releasePreviewUrl(url)
        previewUrls.delete(item.id)
        item.preview = null
    }

    function dispose() {
        fileList.value.forEach(item => {
            abortPreflight(item)
            releasePreview(item)
        })
        preflightQueue.length = 0
        fileList.value = []
    }

    async function runPreflight(item: FileItem) {
        if (!fileList.value.includes(item) || item.preflightStatus === 'skipped') return
        const { controller, version } = nextPreflightTask(item)
        item.preflightStatus = 'running'
        item.preflightError = null
        try {
            const preview = await createPreflightPreview(item.file, controller.signal)
            if (!isCurrentPreflight(item, version)) return
            const response = await preflightPhoto(preview, controller.signal)
            if (!isCurrentPreflight(item, version)) return
            item.preflightResponse = response
            item.preflightStatus = response.status === 'completed' ? 'completed' : 'failed'
            item.preflightId = response.status === 'completed' ? response.id : null
            item.preflightError = response.error
            if (response.status === 'completed') applyPreflight(item)
        } catch (error: any) {
            if (isAbortError(error) || !isCurrentPreflight(item, version)) return
            item.preflightStatus = 'failed'
            item.preflightId = null
            item.preflightError = error?.response?.data?.detail || 'AI 预审未完成，可以手工填写或点击重试'
        } finally {
            if (preflightControllers.get(item.id) === controller) preflightControllers.delete(item.id)
        }
    }

    function drainPreflight() {
        while (preflightActive < 2 && preflightQueue.length) {
            const item = preflightQueue.shift()!
            if (!fileList.value.includes(item) || item.preflightStatus === 'skipped') continue
            preflightActive += 1
            void runPreflight(item).finally(() => {
                preflightActive -= 1
                drainPreflight()
            })
        }
    }

    function queuePreflight(item: FileItem) {
        item.preflightStatus = 'queued'
        item.preflightError = null
        preflightQueue.push(item)
        drainPreflight()
    }

    function addFiles(files: File[]) {
        if (uploading.value) return
        files.forEach(file => {
            const item = reactive<FileItem>({
                id: Math.random().toString(36).slice(2, 11),
                file,
                preview: null,
                width: null,
                height: null,
                status: 'pending',
                progress: 0,
                metadata: createMetadata(metadata.value),
                tags: [],
                preflightId: null,
                preflightStatus: 'queued',
                preflightResponse: null,
                preflightError: null,
            })
            fileList.value.push(item)
            // 月份来自原文件的小段文件头。跳过或重试 AI 预审不应取消、重复这次读取。
            void readCaptureMonth(file).then(month => {
                if (fileList.value.includes(item)) item.captureMonth = month
            })
            queuePreflight(item)

            const preview = createPreviewUrl(file)
            previewUrls.set(item.id, preview)
            item.preview = preview
            const probe = new Image()
            probe.onload = () => {
                if (!fileList.value.includes(item)) return
                item.width = probe.naturalWidth || null
                item.height = probe.naturalHeight || null
            }
            probe.onerror = () => {
                if (!fileList.value.includes(item)) return
                item.status = 'error'
                item.errorMsg = '浏览器无法读取该文件，请重新选择'
            }
            probe.src = preview
        })
    }

    function removeFile(index: number) {
        if (uploading.value) return
        const item = fileList.value[index]
        if (item) {
            abortPreflight(item)
            releasePreview(item)
        }
        fileList.value.splice(index, 1)
    }

    function clearAll() {
        if (uploading.value) return
        dispose()
        fileList.value = []
        metadata.value = createMetadata()
        aigc.value = createAigcState()
    }

    function retryPreflight(index: number) {
        const item = fileList.value[index]
        if (!item || uploading.value || ['uploading', 'success'].includes(item.status)) return
        if (['queued', 'running'].includes(item.preflightStatus)) return
        queuePreflight(item)
    }

    function skipPreflight(index: number) {
        const item = fileList.value[index]
        if (item) abortPreflight(item)
    }

    function skipPendingPreflights() {
        fileList.value.forEach(item => {
            if (['queued', 'running'].includes(item.preflightStatus)) abortPreflight(item)
        })
        preflightQueue.length = 0
    }

    function applyMetadataToAll(source: PhotoMetadataForm, tags: string[]) {
        fileList.value.forEach(item => {
            if (['pending', 'error'].includes(item.status)) {
                item.metadata = createMetadata(source)
                item.tags = [...tags]
            }
        })
    }

    async function runUpload(items: FileItem[], messageApi: any, challengeSlug?: string) {
        if (uploading.value || !aigcReady.value) return
        const queue = items.filter(canStartUpload)
        if (!queue.length) return

        uploading.value = true
        try {
            for (const item of queue) {
                if (item.status === 'pending' && fileList.value.includes(item)) {
                    await uploadSingleFile(item, challengeSlug)
                }
            }
        } finally {
            uploading.value = false
        }

        const succeeded = queue.filter(item => item.status === 'success').length
        const failed = queue.filter(item => item.status === 'error').length
        if (!failed) {
            if (messageApi) messageApi.success(succeeded === 1 ? '上传成功！' : `全部上传成功，共 ${succeeded} 张！`)
        } else if (messageApi) {
            messageApi.warning(`本次上传结束：成功 ${succeeded} 张，失败 ${failed} 张。输入内容已保留，可重试失败作品。`)
        }
    }

    async function startUpload(messageApi: any, challengeSlug?: string) {
        await runUpload(fileList.value.filter(item => item.status === 'pending'), messageApi, challengeSlug)
    }

    function toAigcPayload(): AigcUploadDeclaration {
        const state = aigc.value
        if (state.declared !== true) return { declared: false }
        return {
            declared: true,
            model: state.model.trim() || undefined,
            provider: state.provider.trim() || undefined,
            prompt: state.prompt.trim() || undefined,
            promptPublic: state.promptPublic,
            sourceWorkId: state.sourceWorkId.trim() || undefined,
            faceSwap: state.faceSwap,
            consentConfirmed: state.consentConfirmed,
        }
    }

    watch(
        () => [aigc.value.declared, aigc.value.faceSwap, aigc.value.sourceWorkId],
        () => {
            if (aigc.value.declared !== true || !(aigc.value.faceSwap || aigc.value.sourceWorkId.trim())) {
                if (!aigcConsentRequired.value) aigc.value.consentConfirmed = false
            }
        },
    )

    // 参赛失败只重试报名，不重新上传文件。
    async function joinChallenge(item: FileItem) {
        if (!item.photoId || !item.challengeSlug || item.challengeState === 'joining' || item.challengeState === 'joined') return
        item.challengeState = 'joining'
        item.challengeMessage = '正在加入征集…'
        try {
            const result = await submitPhotoToChallenge(item.challengeSlug, item.photoId)
            item.challengeState = result.ok ? 'joined' : 'failed'
            item.challengeMessage = result.message || (result.ok ? '已加入征集' : '参赛失败')
        } catch (error) {
            const detail = (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
            item.challengeState = 'failed'
            item.challengeMessage = typeof detail === 'string' ? detail : '未能加入征集，请重试'
        }
    }

    async function uploadSingleFile(item: FileItem, challengeSlug?: string) {
        item.status = 'uploading'
        item.progress = 0
        item.errorMsg = undefined

        try {
            const current = item.metadata
            const metadataToSend: any = {}
            if (current.title?.trim()) metadataToSend.title = current.title.trim()
            if (current.author?.trim()) metadataToSend.author = current.author.trim()
            if (current.season) metadataToSend.season = current.season
            if (current.category) metadataToSend.category = current.category
            if (current.campus) metadataToSend.campus = current.campus
            if (Object.keys(current.classifications).length) {
                metadataToSend.classifications = current.classifications
            }
            if (current.description) metadataToSend.description = current.description
            metadataToSend.tags = [...item.tags]
            if (item.preflightStatus === 'completed' && item.preflightId) {
                metadataToSend.preflightId = item.preflightId
            }
            if (license.value) metadataToSend.license = license.value
            metadataToSend.aigc = toAigcPayload()

            const receipt = await uploadPhoto(item.file, metadataToSend, (progressEvent: any) => {
                if (progressEvent.total > 0) {
                    item.progress = Math.min(100, Math.round((progressEvent.loaded * 100) / progressEvent.total))
                } else if (typeof progressEvent.progress === 'number') {
                    item.progress = Math.min(100, Math.round(progressEvent.progress * 100))
                }
            })

            item.progress = 100
            item.photoId = ('photo_id' in receipt && typeof receipt.photo_id === 'string') ? receipt.photo_id : receipt.id
            item.photoStatus = receipt.status
            item.status = 'success'
            item.challengeSlug = challengeSlug
            if (challengeSlug) await joinChallenge(item)
        } catch (error: any) {
            item.status = 'error'
            item.progress = 0
            const detail = error?.response?.data?.detail
            if (typeof detail === 'string' && detail.trim()) {
                item.errorMsg = detail
            } else if (error?.code === 'ECONNABORTED') {
                item.errorMsg = '上传或服务器处理超时，请检查网络后重试'
            } else if (!error?.response) {
                item.errorMsg = '网络连接中断，请检查网络后重试'
            } else {
                item.errorMsg = `上传失败（${error.response.status}），请稍后重试`
            }
        }
    }

    async function retryUpload(index: number, messageApi?: any, challengeSlug?: string) {
        if (uploading.value) return
        const item = fileList.value[index]
        if (item?.status !== 'error') return
        item.status = 'pending'
        item.errorMsg = undefined
        await runUpload([item], messageApi, challengeSlug)
    }

    async function retryFailedUploads(messageApi: any, challengeSlug?: string) {
        if (uploading.value) return
        const failedItems = fileList.value.filter(item => item.status === 'error')
        failedItems.forEach(item => {
            item.status = 'pending'
            item.errorMsg = undefined
        })
        await runUpload(failedItems, messageApi, challengeSlug)
    }

    return {
        fileList,
        uploading,
        metadata,
        license,
        aigc,
        aigcDeclared,
        aigcReady,
        aigcConsentRequired,
        pendingCount,
        successCount,
        errorCount,
        preflightBusyCount,
        uploadReadyCount,
        canUpload,
        dispose,
        addFiles,
        removeFile,
        clearAll,
        startUpload,
        joinChallenge,
        retryUpload,
        retryFailedUploads,
        retryPreflight,
        skipPreflight,
        skipPendingPreflights,
        applyMetadataToAll,
        setTaxonomyFacets,
    }
})
