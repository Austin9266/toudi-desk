// 本机二维码识别：整图 + 分块放大两轮，Vision 与 CoreImage 两个引擎。输出 JSON 数组。
// 用法：qr <图片路径>
#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <CoreImage/CoreImage.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>

static CGImageRef LoadImage(NSString *path) {
  CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], NULL);
  if (!src) return NULL;
  CGImageRef img = CGImageSourceCreateImageAtIndex(src, 0, NULL);
  CFRelease(src);
  return img;
}

// 把 img 的一块（左上角原点的像素矩形）画到白底画布上，按 scale 放大。
static CGImageRef CropScale(CGImageRef img, CGRect r, CGFloat scale) {
  CGImageRef part = CGImageCreateWithImageInRect(img, r);
  if (!part) return NULL;
  size_t w = (size_t)MAX(1, llround(r.size.width * scale)), h = (size_t)MAX(1, llround(r.size.height * scale));
  CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
  CGContextRef ctx = CGBitmapContextCreate(NULL, w, h, 8, 0, cs, (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
  CGColorSpaceRelease(cs);
  if (!ctx) { CGImageRelease(part); return NULL; }
  CGContextSetRGBFillColor(ctx, 1, 1, 1, 1);
  CGContextFillRect(ctx, CGRectMake(0, 0, w, h));
  CGContextSetInterpolationQuality(ctx, scale > 1 ? kCGInterpolationNone : kCGInterpolationHigh);
  CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), part);
  CGImageRef out = CGBitmapContextCreateImage(ctx);
  CGContextRelease(ctx);
  CGImageRelease(part);
  return out;
}

static void Add(NSMutableDictionary *found, NSString *p, double x, double y, double w, double h, NSString *engine) {
  if (!p.length || found[p]) return;
  found[p] = @{@"payload": p, @"x": @(x), @"y": @(y), @"w": @(w), @"h": @(h), @"engine": engine};
}

// tile：待识别的图；region：它在原图中的像素矩形（左上角原点）；W、H：原图尺寸。
static void Detect(CGImageRef tile, CGRect region, double W, double H, NSMutableDictionary *found, CIDetector *ci) {
  @autoreleasepool {
    VNDetectBarcodesRequest *req = [VNDetectBarcodesRequest new];
    req.symbologies = @[VNBarcodeSymbologyQR];
    VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:tile options:@{}];
    NSError *error = nil;
    if ([handler performRequests:@[req] error:&error]) {
      for (VNBarcodeObservation *o in req.results) {
        CGRect b = o.boundingBox;  // 归一化，左下角原点
        Add(found, o.payloadStringValue,
            (region.origin.x + b.origin.x * region.size.width) / W,
            (region.origin.y + (1 - b.origin.y - b.size.height) * region.size.height) / H,
            b.size.width * region.size.width / W, b.size.height * region.size.height / H, @"vision");
      }
    }
    if (ci) {
      double tw = CGImageGetWidth(tile), th = CGImageGetHeight(tile);
      for (CIFeature *f in [ci featuresInImage:[CIImage imageWithCGImage:tile]]) {
        if (![f isKindOfClass:[CIQRCodeFeature class]]) continue;
        CGRect b = f.bounds;  // 像素，左下角原点
        Add(found, ((CIQRCodeFeature *)f).messageString,
            (region.origin.x + b.origin.x / tw * region.size.width) / W,
            (region.origin.y + (1 - (b.origin.y + b.size.height) / th) * region.size.height) / H,
            b.size.width / tw * region.size.width / W, b.size.height / th * region.size.height / H, @"coreimage");
      }
    }
  }
}

// 用边长 side、步长 side/2 的方块扫全图；小块放大到至少 minOut 像素再识别。返回扫过的块数。
static int Sweep(CGImageRef img, double side, double minOut, int budget, NSMutableDictionary *found, CIDetector *ci) {
  double W = CGImageGetWidth(img), H = CGImageGetHeight(img);
  double tw = MIN(side, W), th = MIN(side, H), sx = MAX(1, tw / 2), sy = MAX(1, th / 2);
  int n = 0;
  for (double y = 0; ; y += sy) {
    if (y + th > H) y = MAX(0, H - th);
    for (double x = 0; ; x += sx) {
      if (x + tw > W) x = MAX(0, W - tw);
      if (n >= budget) return n;
      CGRect r = CGRectMake(floor(x), floor(y), floor(tw), floor(th));
      double scale = MAX(1.0, MIN(4.0, minOut / MIN(tw, th)));
      CGImageRef tile = CropScale(img, r, scale);
      if (tile) { Detect(tile, r, W, H, found, ci); CGImageRelease(tile); }
      n++;
      if (x + tw >= W) break;
    }
    if (y + th >= H) break;
  }
  return n;
}

int main(int argc, const char *argv[]) { @autoreleasepool {
  if (argc != 2) return 2;
  CGImageRef img = LoadImage(@(argv[1]));
  if (!img) { fprintf(stderr, "无法读取图片"); return 1; }
  double W = CGImageGetWidth(img), H = CGImageGetHeight(img);
  if (W < 8 || H < 8) { printf("[]"); return 0; }
  NSMutableDictionary *found = [NSMutableDictionary new];
  CIDetector *ci = [CIDetector detectorOfType:CIDetectorTypeQRCode context:nil options:@{CIDetectorAccuracy: CIDetectorAccuracyHigh}];
  // 第一轮：整图。
  Detect(img, CGRectMake(0, 0, W, H), W, H, found, ci);
  // 第二轮：按短边切方块（长图里的二维码在整图里太小）。
  double shortSide = MIN(W, H);
  if (MAX(W, H) > 1.3 * shortSide || shortSide > 1600) Sweep(img, MIN(shortSide, 1400), 1000, 80, found, ci);
  // 第三轮：仍没找到时，用更小的块放大后再扫（小尺寸、低清晰度二维码）。
  if (found.count == 0) Sweep(img, MAX(240, MIN(shortSide, 1400) / 2), 900, 160, found, ci);
  if (found.count == 0) Sweep(img, MAX(160, MIN(shortSide, 1400) / 4), 800, 220, found, ci);
  CGImageRelease(img);
  NSData *data = [NSJSONSerialization dataWithJSONObject:found.allValues options:0 error:nil];
  if (!data) return 1;
  fwrite(data.bytes, 1, data.length, stdout);
  return 0;
}}
