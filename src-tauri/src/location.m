#import <CoreLocation/CoreLocation.h>

// Main-queue, one-shot request. Only an explicit click can open the permission prompt.
typedef void (^SLLocationReply)(double, double, int);
@interface SLWeatherLocation : NSObject <CLLocationManagerDelegate>
@property(nonatomic, strong) CLLocationManager *manager;
@property(nonatomic, copy) SLLocationReply reply;
@property(nonatomic) BOOL ask, started;
@end

@implementation SLWeatherLocation
- (void)finish:(int)status location:(CLLocation *)location {
    if (!self.reply) return;
    self.manager.delegate = nil;
    [self.manager stopUpdatingLocation];
    self.manager = nil;
    CLLocationCoordinate2D point = location.coordinate;
    self.reply(round(point.latitude * 20) / 20, round(point.longitude * 20) / 20, status);
    self.reply = nil;
}
- (void)locationManagerDidChangeAuthorization:(CLLocationManager *)manager {
    if (!self.reply) return;
    switch (manager.authorizationStatus) {
        case kCLAuthorizationStatusNotDetermined:
            if (!self.ask) [self finish:1 location:nil];
            else [manager requestWhenInUseAuthorization];
            break;
        case kCLAuthorizationStatusDenied:
        case kCLAuthorizationStatusRestricted:
            [self finish:2 location:nil];
            break;
        default:
            if (!self.started) {
                self.started = YES;
                [manager requestLocation];
            }
    }
}
- (void)locationManager:(CLLocationManager *)manager didUpdateLocations:(NSArray<CLLocation *> *)locations {
    CLLocation *fix = locations.lastObject;
    BOOL valid = fix && fix.horizontalAccuracy >= 0 && fabs(fix.timestamp.timeIntervalSinceNow) < 900;
    [self finish:valid ? 0 : 3 location:fix];
}
- (void)locationManager:(CLLocationManager *)manager didFailWithError:(NSError *)error {
    [self finish:error.code == kCLErrorDenied ? 2 : 3 location:nil];
}
@end

void sl_weather_location(bool ask, SLLocationReply reply) {
    dispatch_async(dispatch_get_main_queue(), ^{
        SLWeatherLocation *request = [SLWeatherLocation new];
        request.reply = reply;
        request.ask = ask;
        request.manager = [CLLocationManager new];
        request.manager.desiredAccuracy = kCLLocationAccuracyThreeKilometers;
        request.manager.delegate = request;
        // Keep the delegate alive until completion or timeout, including during consent.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (ask ? 45 : 10) * NSEC_PER_SEC),
                       dispatch_get_main_queue(), ^{ [request finish:3 location:nil]; });
    });
}
