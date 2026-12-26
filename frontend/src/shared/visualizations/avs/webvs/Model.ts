// Vendored from webvs 3.0.0 (MIT, see LICENSE-webvs.txt); kept close to upstream.
// Fork: default import — under Vite the namespace object is not the class.
import EventEmitter from "eventemitter3";

interface ISubscription {
    emitter: EventEmitter;
    event: string;
    callback: (...args: any[]) => void;
}

/** What can be listened to, and listens to others until it is done. */
export default abstract class Model extends EventEmitter {
    private subscriptions: ISubscription[] = [];

    /**
     * Add a listener to another EventEmitter.
     *
     * This provides an event subscription list facility. Allowing
     * subclasses to listen to other emitters and remove the listeners
     * with a single call to [[Model.stopListening]], later.
     *
     * @param emitter the event emitter to listen to
     * @param event the name of the event to listen to
     * @param callback the callback for the event handler
     */
    protected listenTo(emitter: EventEmitter, event: string, callback: (...args: any[]) => void) {
        emitter.addListener(event, callback);
        this.subscriptions.push({emitter, event, callback});
    }

    /** Lets go of everything [[Model.listenTo]] subscribed to. */
    protected stopListening() {
        for (const { emitter, event, callback } of this.subscriptions) {
            emitter.removeListener(event, callback);
        }
        this.subscriptions = [];
    }
}
