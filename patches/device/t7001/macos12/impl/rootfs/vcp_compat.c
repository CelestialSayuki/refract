// iPadOS 软件 HEVC 解码器（VCPHEVC.videocodec）在 macOS 上缺的依赖。
// IOSURFACE：顶替 iOS 的 IOSurface.framework（链接时 re-export macOS 的 IOSurface），补 iOS 放在 IOSurface 里、
//            macOS 放在私有 IOSurfaceAccelerator.framework 里的两个函数（转发过去）。
// CMCAPTURE：顶替 macOS 没有的 CMCapture，只有编码器读相机元数据用的键。
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>

#ifdef IOSURFACE
static void *accelerator(const char *name) {
    static void *lib;
    if (!lib)
        lib = dlopen("/System/Library/PrivateFrameworks/IOSurfaceAccelerator.framework/IOSurfaceAccelerator", RTLD_LAZY);
    return lib ? dlsym(lib, name) : NULL;
}

int IOSurfaceAcceleratorCreate(CFAllocatorRef allocator, CFDictionaryRef properties, void **out) {
    int (*real)(CFAllocatorRef, CFDictionaryRef, void **) = accelerator("IOSurfaceAcceleratorCreate");
    return real ? real(allocator, properties, out) : (int)0xe00002c7;            // kIOReturnUnsupported
}

int IOSurfaceAcceleratorTransformSurface(void *accel, void *src, void *dst, CFDictionaryRef options,
                                         void *rect, void *callback, void *a, void *b) {
    int (*real)(void *, void *, void *, CFDictionaryRef, void *, void *, void *, void *) =
        accelerator("IOSurfaceAcceleratorTransformSurface");
    return real ? real(accel, src, dst, options, rect, callback, a, b) : (int)0xe00002c7;
}
#endif

#ifdef CMCAPTURE
#define KEY(name) const CFStringRef name = CFSTR(#name);
KEY(kFigCaptureSampleBufferAttachmentKey_MetadataDictionary)
KEY(kFigCaptureStreamMetadata_AEAverage)
KEY(kFigCaptureStreamMetadata_AGC)
KEY(kFigCaptureStreamMetadata_AWBBGain)
KEY(kFigCaptureStreamMetadata_AWBGGain)
KEY(kFigCaptureStreamMetadata_AWBRGain)
KEY(kFigCaptureStreamMetadata_BrightnessValue)
KEY(kFigCaptureStreamMetadata_CurrentFocusPosition)
KEY(kFigCaptureStreamMetadata_ExposureBias)
KEY(kFigCaptureStreamMetadata_ExposureTime)
KEY(kFigCaptureStreamMetadata_FocusScoresArray)
KEY(kFigCaptureStreamMetadata_ISOSpeedRating)
KEY(kFigCaptureStreamMetadata_NormalizedSNR)
KEY(kFigCaptureStreamMetadata_SNR)
KEY(kFigCaptureStreamMetadata_SensorID)
KEY(kFigCaptureStreamMetadata_TemporalMotion)
KEY(kFigCaptureStreamMetadata_ispDGain)
KEY(kFigCaptureStreamMetadata_sensorDGain)
KEY(kFigFaceDetectionMetadataArray)
KEY(kFigFaceDetectionMetadata_FaceID)
KEY(kFigFaceDetectionMetadata_Rect)
KEY(kFigFaceDetectionMetadata_Roll)
KEY(kFigFaceDetectionMetadata_Yaw)
#endif
