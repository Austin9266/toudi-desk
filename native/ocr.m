#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
int main(int argc,const char *argv[]) { @autoreleasepool {
 if(argc!=2)return 2;
 VNRecognizeTextRequest *request=[VNRecognizeTextRequest new];
 request.recognitionLevel=VNRequestTextRecognitionLevelAccurate;
 request.recognitionLanguages=@[@"zh-Hans",@"en-US"];
 request.usesLanguageCorrection=NO;
 request.usesCPUOnly=YES;
 NSError *error=nil;
 VNImageRequestHandler *handler=[[VNImageRequestHandler alloc] initWithURL:[NSURL fileURLWithPath:@(argv[1])] options:@{}];
 if(![handler performRequests:@[request] error:&error]){fprintf(stderr,"%s",error.localizedDescription.UTF8String);return 1;}
 NSMutableArray *boxes=[NSMutableArray new];
 for(VNRecognizedTextObservation *o in request.results){VNRecognizedText *c=[[o topCandidates:1] firstObject];if(!c)continue;CGRect r=o.boundingBox; NSMutableArray *candidates=[NSMutableArray new]; for(VNRecognizedText *t in [o topCandidates:5]){[candidates addObject:@{@"text":t.string,@"confidence":@(t.confidence)}];}
 [boxes addObject:@{@"text":c.string,@"x":@(r.origin.x),@"y":@(1-r.origin.y-r.size.height),@"w":@(r.size.width),@"h":@(r.size.height),@"confidence":@(c.confidence),@"candidates":candidates}];}
 NSData *data=[NSJSONSerialization dataWithJSONObject:boxes options:0 error:&error];
 if(!data)return 1;fwrite(data.bytes,1,data.length,stdout);return 0;
}}
