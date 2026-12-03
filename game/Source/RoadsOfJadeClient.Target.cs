using UnrealBuildTool;

public class RoadsOfJadeClientTarget : TargetRules
{
    public RoadsOfJadeClientTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Client;
        DefaultBuildSettings = BuildSettingsVersion.V7;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_8;
        ExtraModuleNames.Add("RoadsOfJade");
    }
}
