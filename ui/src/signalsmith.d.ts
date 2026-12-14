// The signalsmith-stretch package ships no TypeScript types; this is the one function we use.
declare module "signalsmith-stretch" {
  const SignalsmithStretch: (ctx: BaseAudioContext, options?: AudioWorkletNodeOptions) => Promise<AudioWorkletNode>;
  export default SignalsmithStretch;
}
