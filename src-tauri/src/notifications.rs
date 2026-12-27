use block2::{DynBlock, RcBlock};
use objc2::{
    define_class, msg_send,
    rc::Retained,
    runtime::{Bool, ProtocolObject},
    ClassType,
};
use objc2_foundation::{NSError, NSObject, NSObjectProtocol, NSString};
use objc2_user_notifications::{
    UNAuthorizationOptions, UNMutableNotificationContent, UNNotification,
    UNNotificationPresentationOptions, UNNotificationRequest, UNUserNotificationCenter,
    UNUserNotificationCenterDelegate,
};
use std::sync::OnceLock;
use tokio::sync::mpsc;

define_class!(
    #[unsafe(super = NSObject)]
    struct WhisperpunkNotificationPresenter;
    unsafe impl NSObjectProtocol for WhisperpunkNotificationPresenter {}
    unsafe impl UNUserNotificationCenterDelegate for WhisperpunkNotificationPresenter {
        #[unsafe(method(userNotificationCenter:willPresentNotification:withCompletionHandler:))]
        fn present(
            &self,
            _center: &UNUserNotificationCenter,
            _notice: &UNNotification,
            completion: &DynBlock<dyn Fn(UNNotificationPresentationOptions)>,
        ) {
            completion
                .call((UNNotificationPresentationOptions::Banner
                    | UNNotificationPresentationOptions::List,));
        }
    }
);

pub fn init() {
    // Notification Center keeps a weak delegate. Retain it for the app's lifetime.
    static PRESENTER: OnceLock<Retained<WhisperpunkNotificationPresenter>> = OnceLock::new();
    let delegate = PRESENTER
        .get_or_init(|| unsafe { msg_send![WhisperpunkNotificationPresenter::class(), new] });
    UNUserNotificationCenter::currentNotificationCenter()
        .setDelegate(Some(ProtocolObject::from_ref(&**delegate)));
}

pub struct Notice {
    pub identifier: String,
    pub group: &'static str,
    pub title: &'static str,
    pub body: String,
}

// macOS records the first permission decision and respects later changes in System Settings.
// Return false for a user-disabled notification, and an error for a retryable delivery failure.
pub async fn post(notice: Notice) -> Result<bool, String> {
    schedule(notice, None).await
}

pub async fn access_status() -> Result<&'static str, String> {
    use objc2_user_notifications::UNNotificationSettings;
    let (tx, mut rx) = mpsc::channel(1);
    {
        let callback = RcBlock::new(move |settings: std::ptr::NonNull<UNNotificationSettings>| {
            let state = match unsafe { settings.as_ref() }.authorizationStatus().0 {
                0 => "ask",
                1 => "denied",
                2 => "ready",
                3 | 4 => "limited",
                _ => "unknown",
            };
            let _ = tx.try_send(state);
        });
        UNUserNotificationCenter::currentNotificationCenter()
            .getNotificationSettingsWithCompletionHandler(&callback);
    }
    rx.recv().await.ok_or_else(|| "Notification check stopped".into())
}

pub async fn authorize() -> Result<bool, String> {
    let (tx, mut permission) = mpsc::channel(1);
    {
        let completion = RcBlock::new(move |allowed: Bool, error: *mut NSError| {
            let result = match unsafe { error.as_ref() } {
                Some(e) => Err(e.localizedDescription().to_string()),
                None => Ok(allowed.as_bool()),
            };
            let _ = tx.try_send(result);
        });
        UNUserNotificationCenter::currentNotificationCenter()
            .requestAuthorizationWithOptions_completionHandler(
                UNAuthorizationOptions::Alert,
                &completion,
            );
    }
    permission.recv().await.ok_or("Notification permission check stopped")?
}

pub async fn schedule(notice: Notice, seconds: Option<u32>) -> Result<bool, String> {
    if !authorize().await? {
        return Ok(false);
    }
    let (tx, mut delivery) = mpsc::channel(1);
    {
        let content = UNMutableNotificationContent::new();
        content.setTitle(&NSString::from_str(notice.title));
        content.setBody(&NSString::from_str(&notice.body));
        content.setThreadIdentifier(&NSString::from_str(notice.group));
        let trigger = seconds.map(|s| objc2_user_notifications::UNTimeIntervalNotificationTrigger::triggerWithTimeInterval_repeats(s.into(), false));
        // The permission prompt can stay open longer than the entire countdown.
        let identifier = match seconds {
            Some(seconds) => {
                let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e| e.to_string())?;
                let deadline = now.as_secs() + u64::from(seconds) + u64::from(now.subsec_nanos() > 0);
                format!("{}.{deadline}.{seconds}.{}", notice.identifier, now.as_nanos())
            }
            None => notice.identifier,
        };
        let request = UNNotificationRequest::requestWithIdentifier_content_trigger(
            &NSString::from_str(&identifier),
            &content,
            trigger.as_deref().map(|t| &**t),
        );
        let completion = RcBlock::new(move |error: *mut NSError| {
            let result = match unsafe { error.as_ref() } {
                Some(e) => Err(e.localizedDescription().to_string()),
                None => Ok(true),
            };
            let _ = tx.try_send(result);
        });
        UNUserNotificationCenter::currentNotificationCenter()
            .addNotificationRequest_withCompletionHandler(&request, Some(&completion));
    }
    delivery
        .recv()
        .await
        .ok_or("Notification delivery stopped")?
}

pub async fn timers() -> Result<Vec<String>, String> {
    use objc2_foundation::NSArray;
    use std::ptr::NonNull;
    let (tx, rx) = tokio::sync::oneshot::channel();
    {
        let sender = std::sync::Mutex::new(Some(tx));
        let callback = RcBlock::new(move |requests: NonNull<NSArray<UNNotificationRequest>>| {
            let ids = unsafe { requests.as_ref() }.iter().map(|r| r.identifier().to_string())
                .filter(|id| id.starts_with("punk-timer.")).collect();
            if let Some(tx) = sender.lock().unwrap().take() { let _ = tx.send(ids); }
        });
        UNUserNotificationCenter::currentNotificationCenter()
            .getPendingNotificationRequestsWithCompletionHandler(&callback);
    }
    rx.await.map_err(|_| "Cannot read timers".into())
}

pub fn cancel_timer(id: &str) {
    let ids = objc2_foundation::NSArray::from_retained_slice(&[NSString::from_str(id)]);
    UNUserNotificationCenter::currentNotificationCenter().removePendingNotificationRequestsWithIdentifiers(&ids);
}
