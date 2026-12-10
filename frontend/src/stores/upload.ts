import { defineStore } from 'pinia'
import { ref, computed, reactive, watch } from 'vue'
import { uploadPhoto } from '../api/photo'
import type { AigcUploadDeclaration } from '../types/photo'

/** 投稿时的 AIGC 声明（法定要求，未选不允许提交） */
export interface AigcDeclarationState {
    /** null = 尚未选择，禁止提交 */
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


export interface FileItem {
    file: File
    preview: string | null
    /** 原始像素尺寸，用于预览按真实比例展示（不裁切） */
    width: number | null
    height: number | null
    status: 'pending' | 'uploading' | 'success' | 'error'
    progress: number
    errorMsg?: string
    // UUID for tracking identity if needed
    id: string
}

export const useUploadStore = defineStore('upload', () => {
    // State
    const fileList = ref<FileItem[]>([])
    const uploading = ref(false)
    const metadata = ref({
        title: null as string | null,
        author: null as string | null,
        season: null as string | null,
        category: null as string | null,
        campus: null as string | null,
        classifications: {} as Record<string, number | number[]>,
        description: null as string | null,
    })
    const aigc = ref<AigcDeclarationState>(createAigcState())

    // Getters
    const pendingCount = computed(() => {
        return fileList.value.filter(item => item.status === 'pending').length
    })

    const successCount = computed(() => {
        return fileList.value.filter(item => item.status === 'success').length
    })

    const errorCount = computed(() => {
        return fileList.value.filter(item => item.status === 'error').length
    })

    /** 图生图 / 换脸类：必须确认已获得被摄者书面同意（后端 400 校验） */
    const aigcConsentRequired = computed(() => {
        return aigc.value.declared === true && (aigc.value.faceSwap || aigc.value.sourceWorkId.trim() !== '')
    })

    /** 是否已满足 AIGC 法定声明要求，可用于提交 */
    const aigcDeclared = computed(() => aigc.value.declared !== null)
    const aigcReady = computed(() => {
        if (aigc.value.declared !== true) return aigc.value.declared === false
        return !aigcConsentRequired.value || aigc.value.consentConfirmed
    })

    const canUpload = computed(() => {
        return pendingCount.value > 0 && !uploading.value && aigcReady.value
    })

    // Actions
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
            })
            fileList.value.push(item)

            const reader = new FileReader()
            reader.onload = (e) => {
                const preview = e.target?.result as string
                item.preview = preview
                const probe = new Image()
                probe.onload = () => {
                    item.width = probe.naturalWidth || null
                    item.height = probe.naturalHeight || null
                }
                probe.src = preview
            }
            reader.onerror = () => {
                item.status = 'error'
                item.errorMsg = '浏览器无法读取该文件，请重新选择'
            }
            reader.readAsDataURL(file)
        })
    }

    function removeFile(index: number) {
        if (uploading.value) return
        fileList.value.splice(index, 1)
    }

    function clearAll() {
        if (uploading.value) return
        fileList.value = []
        metadata.value = {
            title: null,
            author: null,
            season: null,
            category: null,
            campus: null,
            classifications: {},
            description: null,
        }
        aigc.value = createAigcState()
    }

    async function runUpload(items: FileItem[], messageApi: any) {
        if (uploading.value || !aigcReady.value) return
        const queue = items.filter(item => item.status === 'pending')
        if (!queue.length) return

        uploading.value = true
        try {
            for (const item of queue) {
                if (item.status === 'pending' && fileList.value.includes(item)) {
                    await uploadSingleFile(item)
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

    async function startUpload(messageApi: any) {
        await runUpload(fileList.value.filter(item => item.status === 'pending'), messageApi)
    }

    /** 组装上传用 AIGC 声明（选「否」时只发 declared=false，不夹带 AI 字段） */
    function toAigcPayload(): AigcUploadDeclaration {
        const state = aigc.value
        if (state.declared !== true) {
            return { declared: false }
        }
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

    // 取消「是」或取消图生图/换脸时，清掉不再需要的同意勾选，避免误提交
    watch(
        () => [aigc.value.declared, aigc.value.faceSwap, aigc.value.sourceWorkId],
        () => {
            if (aigc.value.declared !== true || !(aigc.value.faceSwap || aigc.value.sourceWorkId.trim())) {
                if (!aigcConsentRequired.value) aigc.value.consentConfirmed = false
            }
        },
    )

    async function uploadSingleFile(item: FileItem) {
        item.status = 'uploading'
        item.progress = 0
        item.errorMsg = undefined

        try {
            const metadataToSend: any = {}
            if (metadata.value.title?.trim()) metadataToSend.title = metadata.value.title.trim()
            if (metadata.value.author?.trim()) metadataToSend.author = metadata.value.author.trim()
            if (metadata.value.season) metadataToSend.season = metadata.value.season
            if (metadata.value.category) metadataToSend.category = metadata.value.category
            if (metadata.value.campus) metadataToSend.campus = metadata.value.campus
            if (Object.keys(metadata.value.classifications).length) {
                metadataToSend.classifications = metadata.value.classifications
            }
            if (metadata.value.description) metadataToSend.description = metadata.value.description
            metadataToSend.aigc = toAigcPayload()

            await uploadPhoto(item.file, metadataToSend, (progressEvent: any) => {
                if (progressEvent.total > 0) {
                    item.progress = Math.min(100, Math.round((progressEvent.loaded * 100) / progressEvent.total))
                } else if (typeof progressEvent.progress === 'number') {
                    item.progress = Math.min(100, Math.round(progressEvent.progress * 100))
                }
            })

            item.progress = 100
            item.status = 'success'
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

    async function retryUpload(index: number, messageApi?: any) {
        if (uploading.value) return
        const item = fileList.value[index]
        if (item?.status !== 'error') return
        item.status = 'pending'
        item.errorMsg = undefined
        await runUpload([item], messageApi)
    }

    async function retryFailedUploads(messageApi?: any) {
        if (uploading.value) return
        const failedItems = fileList.value.filter(item => item.status === 'error')
        failedItems.forEach(item => {
            item.status = 'pending'
            item.errorMsg = undefined
        })
        await runUpload(failedItems, messageApi)
    }

    return {
        fileList,
        uploading,
        metadata,
        aigc,
        aigcDeclared,
        aigcReady,
        aigcConsentRequired,
        pendingCount,
        successCount,
        errorCount,
        canUpload,
        addFiles,
        removeFile,
        clearAll,
        startUpload,
        retryUpload,
        retryFailedUploads,
    }
})
