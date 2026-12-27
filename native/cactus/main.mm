#import <Foundation/Foundation.h>
#include "needle.h"
#include <iostream>
#include <vector>
#include <cmath>
#include <cstring>

static NSString *failure() { const char *e = needle_last_error(); return e ? @(e) : @"Cactus runtime failed"; }
static NSDictionary *parse(const char *buffer) {
    NSError *error = nil;
    id result = [NSJSONSerialization JSONObjectWithData:[NSData dataWithBytes:buffer length:strlen(buffer)] options:0 error:&error];
    if (![result isKindOfClass:[NSDictionary class]]) @throw [NSException exceptionWithName:@"Cactus" reason:@"Invalid runtime JSON" userInfo:nil];
    return result;
}
static void load(NSString *path) {
    NSData *data = [NSData dataWithContentsOfFile:path];
    if (!data || needle_load((const unsigned char *)data.bytes, data.length) < 0)
        @throw [NSException exceptionWithName:@"Cactus" reason:data ? failure() : @"Cactus models missing. Run scripts/setup-cactus.py." userInfo:nil];
}
static std::vector<float> wav(NSString *path) {
    NSData *data = [NSData dataWithContentsOfFile:path];
    const unsigned char *p = (const unsigned char *)data.bytes;
    if (data.length < 44 || memcmp(p,"RIFF",4) || memcmp(p+8,"WAVE",4)) @throw [NSException exceptionWithName:@"WAV" reason:@"Expected PCM16 WAV" userInfo:nil];
    auto u16 = [](const unsigned char *s) { return (unsigned)s[0] | (unsigned)s[1]<<8; };
    auto u32 = [](const unsigned char *s) { return (unsigned)s[0] | (unsigned)s[1]<<8 | (unsigned)s[2]<<16 | (unsigned)s[3]<<24; };
    bool format = false;
    std::vector<float> pcm;
    for (size_t at=12; at+8<=data.length;) {
        unsigned n=u32(p+at+4); size_t begin=at+8;
        if (n>data.length-begin) @throw [NSException exceptionWithName:@"WAV" reason:@"Truncated WAV" userInfo:nil];
        if (!memcmp(p+at,"fmt ",4) && n>=16) format=u16(p+begin)==1 && u16(p+begin+2)==1 && u32(p+begin+4)==16000 && u16(p+begin+14)==16;
        if (!memcmp(p+at,"data",4)) {
            if (!format || n%2 || n>120*16000*2) @throw [NSException exceptionWithName:@"WAV" reason:@"Expected 16 kHz mono PCM16, at most 120 seconds" userInfo:nil];
            for (size_t i=begin;i<begin+n;i+=2) pcm.push_back((int16_t)u16(p+i)/32768.0f);
        }
        at=begin+n+(n&1);
    }
    if (!format || pcm.empty()) @throw [NSException exceptionWithName:@"WAV" reason:@"Empty or unsupported WAV" userInfo:nil];
    return pcm;
}
static NSDictionary *transcribe(NSString *path, NSString *language) {
    if ([language isEqualToString:@"ru"]) @throw [NSException exceptionWithName:@"Whistle" reason:@"Russian speech requires the Default engine" userInfo:nil];
    auto pcm=wav(path);
    NSMutableArray *words=[NSMutableArray array];
    NSMutableArray *texts=[NSMutableArray array];
    const size_t cap=30*16000, stride=29*16000;
    std::vector<char> buffer(262144);
    int chunks=0;
    for (size_t start=0;start<pcm.size();start+=stride) {
        size_t length=std::min(cap,pcm.size()-start);
        // English is the supported member of the user's EN/RU pair in Whistle.
        if (needle_transcribe(pcm.data()+start,(int)length,"en",nullptr,1,buffer.data(),(int)buffer.size())<0)
            @throw [NSException exceptionWithName:@"Whistle" reason:failure() userInfo:nil];
        NSDictionary *result=parse(buffer.data());
        NSArray *part=result[@"words"];
        if (![part isKindOfClass:[NSArray class]]) @throw [NSException exceptionWithName:@"Whistle" reason:@"Missing word timestamps; cannot join chunks reliably" userInfo:nil];
        double offset=(double)start/16000, lower=start ? offset+0.5 : 0, upper=start+length<pcm.size() ? offset+29.5 : (double)pcm.size()/16000+1;
        for (NSDictionary *word in part) {
            double a=[word[@"start"] doubleValue]+offset,b=[word[@"end"] doubleValue]+offset;
            double middle=(a+b)/2;
            if (middle<lower || middle>=upper) continue;
            NSMutableDictionary *item=[word mutableCopy]; item[@"start"]=@(a);item[@"end"]=@(b);
            [words addObject:item];
            if ([word[@"word"] isKindOfClass:[NSString class]]) [texts addObject:word[@"word"]];
        }
        // One-pass output retains the model's own punctuation and spacing.
        if (pcm.size()<=cap) return result;
        chunks++;
        if (start+length>=pcm.size()) break;
    }
    return @{@"text":[texts componentsJoinedByString:@" "],@"words":words,@"chunks":@(chunks)};
}
int main(int argc,char **argv) {
    @autoreleasepool {
        if (argc!=3) { std::cerr<<"Usage: whisperpunk-cactus speech|decision model.cact\n";return 2; }
        @try { load(@(argv[2])); }
        @catch(NSException *e) { std::cout<<[[NSString stringWithFormat:@"%@\n",[[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:@{@"error":e.reason} options:0 error:nil] encoding:NSUTF8StringEncoding]] UTF8String];return 1; }
        std::string line;
        while (std::getline(std::cin,line)) { @autoreleasepool { @try {
            NSDictionary *body=parse(line.c_str()); NSDictionary *result;
            if (!strcmp(argv[1],"speech")) {
                result=body[@"path"] && body[@"path"]!=[NSNull null] ? transcribe(body[@"path"],body[@"language"]) : @{@"ready":@YES};
            } else {
                NSData *tools=[NSJSONSerialization dataWithJSONObject:body[@"tools"] options:0 error:nil];
                NSString *schema=[[NSString alloc] initWithData:tools encoding:NSUTF8StringEncoding];
                if (!schema || needle_init([body[@"hints"] UTF8String],schema.UTF8String,nullptr)<0) @throw [NSException exceptionWithName:@"Needle" reason:failure() userInfo:nil];
                needle_reset();
                std::vector<char> buffer(65536);
                if (needle_complete([body[@"transcript"] UTF8String],nullptr,0,256,buffer.data(),(int)buffer.size())<0) @throw [NSException exceptionWithName:@"Needle" reason:failure() userInfo:nil];
                result=parse(buffer.data());
            }
            NSData *out=[NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
            std::cout.write((const char *)out.bytes,out.length);std::cout<<std::endl;
        } @catch(NSException *e) {
            NSData *out=[NSJSONSerialization dataWithJSONObject:@{@"error":e.reason ?: @"Cactus failed"} options:0 error:nil];
            std::cout.write((const char *)out.bytes,out.length);std::cout<<std::endl;
        } } }
    }
}
