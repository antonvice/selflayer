// Window-local desktop refraction. Only the requested crop reaches Metal.
// No display link, audio, cursor or persisted frames.
#import <AppKit/AppKit.h>
#import <Metal/Metal.h>
#import <QuartzCore/CAMetalLayer.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#import <objc/runtime.h>
#import <os/log.h>

#define MSL(...) @#__VA_ARGS__
static NSString *const source = @"#include <metal_stdlib>\n" MSL(
using namespace metal;
vertex float4 triangle(uint i [[vertex_id]]) {
    return float4(i==1 ? 3.0 : -1.0, i==2 ? 3.0 : -1.0, 0, 1);
}
fragment half4 lens(float4 pos [[position]], texture2d<half> scene [[texture(0)]],
                    constant float4 &params [[buffer(0)]]) {
    constexpr sampler s(coord::pixel, address::clamp_to_edge, filter::linear);
    float2 halfSize = float2(scene.get_width(), scene.get_height()) * .5;
    float2 p = pos.xy - halfSize;
    float r = params.x;
    // The island continues past the top edge, with no upper bevel or corners.
    float2 q = float2(abs(p.x), params.z > .5 ? p.y : abs(p.y)) - halfSize + r;
    float2 corner = max(q, 0.0);
    float d = r - length(corner) - min(max(q.x,q.y), 0.0);
    float2 n = sign(p) * (length(corner) > .001 ? normalize(corner) :
                           (q.x > q.y ? float2(1,0) : float2(0,1)));
    float bevel = 1.0 - smoothstep(0.,r*.88,d);
    float2 bend = n * (r * .71 * bevel);
    float2 uv = pos.xy - bend;
    // A compact frosted centre keeps text readable. Sharpen the curved perimeter.
    float2 f = float2(mix(2.4, .65, bevel),0);
    half3 c = (scene.sample(s,uv+f).rgb + scene.sample(s,uv-f).rgb +
               scene.sample(s,uv+f.yx).rgb + scene.sample(s,uv-f.yx).rgb) * .25h;
    if (bevel > .01) {
        c.r = mix(c.r,scene.sample(s,uv-.065*bend).r,.6h);
        c.b = mix(c.b,scene.sample(s,uv+.065*bend).b,.6h);
    }
    c += half(.18 * bevel * pow(abs(dot(n,float2(.64,.768))),4.0));
    float alpha = mix(params.y,1.,bevel) * smoothstep(-.5,.5,d);
    return half4(c * half(alpha), half(alpha));
}
);

static id<MTLRenderPipelineState> pipeline;
static void preparePipeline(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        NSError *error = nil;
        id<MTLLibrary> lib = [gpu newLibraryWithSource:source options:nil error:&error];
        if (lib) {
            MTLRenderPipelineDescriptor *d = [MTLRenderPipelineDescriptor new];
            d.vertexFunction = [lib newFunctionWithName:@"triangle"];
            d.fragmentFunction = [lib newFunctionWithName:@"lens"];
            d.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
            pipeline = [gpu newRenderPipelineStateWithDescriptor:d error:&error];
        }
        if (!pipeline) NSLog(@"Selflayer lens shader unavailable: %@",error);
    });
}

API_AVAILABLE(macos(12.3))
@interface SLLens : NSView<SCStreamOutput, SCStreamDelegate> {
    SCStream *stream;
    SCStreamConfiguration *config;
    uint64_t previous;
    unsigned unchanged;
    id<MTLCommandQueue> commands;
    CVMetalTextureCacheRef cache;
    BOOL busy, starting;
    NSUInteger frames;
    double gpuTime, started;
}
@property NSRect crop;
@property CGDirectDisplayID display;
@property int kind;
@end

static char lensKey;
@implementation SLLens
- (NSView *)hitTest:(NSPoint)point { return nil; }
- (void)dealloc { if (cache) CFRelease(cache); }

- (void)stop {
    if (!self.superview) return;
    NSWindow *window = self.window;
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [self removeFromSuperview];
    SCStream *old = stream;
    stream = nil;
    if (!starting) [old stopCaptureWithCompletionHandler:nil];
    os_log(OS_LOG_DEFAULT, "Selflayer lens %d closed, %lu frames, %.2f ms GPU over %.2f s",
           self.kind,(unsigned long)frames,gpuTime*1000,CACurrentMediaTime()-started);
    objc_setAssociatedObject(window,&lensKey,nil,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}
- (void)visibilityChanged:(NSNotification *)note {
    if (!self.window.visible) [self stop];
}
- (void)stream:(SCStream *)sender didStopWithError:(NSError *)error {
    dispatch_async(dispatch_get_main_queue(), ^{ if (self->stream == sender) [self stop]; });
}
- (void)begin {
    started = CACurrentMediaTime();
    // Coalesce layout during opening. A closed or resized view cannot start late.
    __weak SLLens *weak = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 80000000), dispatch_get_main_queue(), ^{
        if (!weak.window.visible) { [weak stop]; return; }
        [SCShareableContent getShareableContentExcludingDesktopWindows:NO onScreenWindowsOnly:YES
            completionHandler:^(SCShareableContent *content, NSError *error) {
            if (!error) preparePipeline();
            dispatch_async(dispatch_get_main_queue(), ^{ [weak configure:content]; });
        }];
    });
}
- (void)configure:(SCShareableContent *)content {
    if (!pipeline || !self.window.visible) { [self stop]; return; }
    SCDisplay *screen = nil;
    SCRunningApplication *app = nil;
    for (SCDisplay *d in content.displays) if (d.displayID == self.display) screen = d;
    for (SCRunningApplication *a in content.applications)
        if (a.processID == NSProcessInfo.processInfo.processIdentifier) app = a;
    if (!screen || !app) { [self stop]; return; }
    SCContentFilter *filter = [[SCContentFilter alloc] initWithDisplay:screen
        excludingApplications:@[app] exceptingWindows:@[]];
    SCStreamConfiguration *cfg = [SCStreamConfiguration new];
    config = cfg;
    cfg.sourceRect = self.crop;
    cfg.width = (size_t)round(self.crop.size.width);
    cfg.height = (size_t)round(self.crop.size.height);
    cfg.minimumFrameInterval = CMTimeMake(1, self.kind == 0 ? 18 : 12);
    if (@available(macOS 14.0, *)) cfg.captureResolution = SCCaptureResolutionNominal;
    cfg.queueDepth = 3;
    cfg.showsCursor = NO;
    cfg.pixelFormat = kCVPixelFormatType_32BGRA;
    commands = [pipeline.device newCommandQueue];
    if (!commands || CVMetalTextureCacheCreate(NULL,NULL,pipeline.device,NULL,&cache) != kCVReturnSuccess) {
        [self stop]; return;
    }
    CAMetalLayer *surface = [CAMetalLayer layer];
    surface.device = pipeline.device;
    surface.opaque = NO;
    surface.pixelFormat = MTLPixelFormatBGRA8Unorm;
    surface.drawableSize = CGSizeMake(cfg.width,cfg.height);
    surface.cornerRadius = self.kind == 0 ? 26 : self.kind == 1 ? 23 : 0;
    surface.masksToBounds = YES;
    self.layer = surface;
    self.wantsLayer = YES;
    surface.drawableSize = CGSizeMake(cfg.width,cfg.height);
    stream = [[SCStream alloc] initWithFilter:filter configuration:cfg delegate:self];
    if (![stream addStreamOutput:self type:SCStreamOutputTypeScreen sampleHandlerQueue:dispatch_get_main_queue() error:nil]) {
        [self stop]; return;
    }
    starting = YES;
    SCStream *capturing = stream;
    [stream startCaptureWithCompletionHandler:^(NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            self->starting = NO;
            if (error) [self stop];
            else if (!self.superview) [capturing stopCaptureWithCompletionHandler:nil];
        });
    }];
}
// WindowServer can mark the entire crop dirty even if only another window changed.
// Compare a sparse grid in the shared surface. Keep only the last checksum.
- (BOOL)changed:(CVPixelBufferRef)image {
    if (CVPixelBufferLockBaseAddress(image,kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) return YES;
    const uint8_t *data = CVPixelBufferGetBaseAddress(image);
    size_t stride = CVPixelBufferGetBytesPerRow(image);
    size_t w = CVPixelBufferGetWidth(image), h = CVPixelBufferGetHeight(image);
    uint64_t sum = 0;
    for (size_t y = 2; y < h; y += 6) {
        const uint32_t *row = (const uint32_t *)(data + y * stride);
        for (size_t x = 2; x < w; x += 6) sum = sum * 31 + row[x];
    }
    CVPixelBufferUnlockBaseAddress(image,kCVPixelBufferLock_ReadOnly);
    BOOL same = frames && previous == sum;
    previous = sum;
    BOOL slow = unchanged >= 5;
    unchanged = same ? unchanged + 1 : 0;
    if (slow != (unchanged >= 5)) {
        config.minimumFrameInterval = CMTimeMake(1, same ? 2 : self.kind == 0 ? 18 : 12);
        [stream updateConfiguration:config completionHandler:nil];
    }
    return !same;
}
- (void)stream:(SCStream *)sender didOutputSampleBuffer:(CMSampleBufferRef)sample ofType:(SCStreamOutputType)type {
    if (sender != stream || busy || !CMSampleBufferIsValid(sample)) return;
    if (!self.window.visible) { [self stop]; return; }
    NSArray *attachments = (__bridge NSArray *)CMSampleBufferGetSampleAttachmentsArray(sample, NO);
    NSNumber *status = attachments.firstObject[SCStreamFrameInfoStatus];
    CVPixelBufferRef image = CMSampleBufferGetImageBuffer(sample);
    if (!image || !status || status.integerValue != SCFrameStatusComplete || ![self changed:image]) return;
    CVMetalTextureRef ref = NULL;
    if (CVMetalTextureCacheCreateTextureFromImage(NULL,cache,image,NULL,MTLPixelFormatBGRA8Unorm,
            CVPixelBufferGetWidth(image),CVPixelBufferGetHeight(image),0,&ref) != kCVReturnSuccess) return;
    CAMetalLayer *layer = (CAMetalLayer *)self.layer;
    id<CAMetalDrawable> dst = [layer nextDrawable];
    if (!dst) { CFRelease(ref); return; }
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = dst.texture;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLCommandBuffer> cmd = [commands commandBuffer];
    id<MTLRenderCommandEncoder> e = [cmd renderCommandEncoderWithDescriptor:pass];
    [e setRenderPipelineState:pipeline];
    [e setFragmentTexture:CVMetalTextureGetTexture(ref) atIndex:0];
    BOOL island = self.kind == 2;
    // Match the 19 pt lower corners of the native island, inset by 2 pt.
    float params[] = {island ? 17.f : layer.cornerRadius, island ? .18f : 1.f, island, 0.f};
    [e setFragmentBytes:params length:sizeof(params) atIndex:0];
    [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [e endEncoding];
    [cmd presentDrawable:dst];
    busy = YES;
    [cmd addCompletedHandler:^(id<MTLCommandBuffer> done) {
        CFRelease(ref);
        double elapsed = done.GPUEndTime - done.GPUStartTime;
        dispatch_async(dispatch_get_main_queue(), ^{
            self->busy = NO;
            self->frames++;
            self->gpuTime += elapsed;
        });
    }];
    [cmd commit];
}
@end

// Called on AppKit's main thread with a top-left rect in window points.
// kind: 0 launcher, 1 activity card, 2 expanded speech island. Empty stops it.
void sl_lens(NSWindow *window, int kind, double x, double y, double w, double h) {
    if (@available(macOS 12.3, *)) {
        SLLens *old = objc_getAssociatedObject(window,&lensKey);
        NSScreen *screen = window.screen;
        NSRect frame = NSMakeRect(x,window.contentView.bounds.size.height-y-h,w,h);
        NSRect global = [window convertRectToScreen:frame];
        NSRect crop = NSMakeRect(NSMinX(global)-NSMinX(screen.frame),NSMaxY(screen.frame)-NSMaxY(global),w,h);
        CGDirectDisplayID display = [screen.deviceDescription[@"NSScreenNumber"] unsignedIntValue];
        BOOL show = window.visible && w >= 20 && h >= 20 && NSContainsRect(screen.frame,global)
            && !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceTransparency
            && !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldIncreaseContrast;
        if (show && old.superview && old.display == display && NSEqualRects(old.crop,crop)) return;
        [old stop];
        if (!show) return;
        if (!CGPreflightScreenCaptureAccess()) {
            os_log(OS_LOG_DEFAULT,"Selflayer lens unavailable without Screen Recording");
            return;
        }
        if (window.contentView.flipped) frame.origin.y = y;
        SLLens *v = [[SLLens alloc] initWithFrame:frame];
        v.crop = crop;
        v.display = display;
        v.kind = kind;
        if (kind == 2) v.alphaValue = .44;
        [window.contentView addSubview:v positioned:NSWindowBelow relativeTo:nil];
        objc_setAssociatedObject(window,&lensKey,v,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        [NSNotificationCenter.defaultCenter addObserver:v selector:@selector(visibilityChanged:)
            name:NSWindowDidChangeOcclusionStateNotification object:window];
        [v begin];
    }
}
