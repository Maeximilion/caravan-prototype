#include "CharacterProfile.h"

#if WITH_DEV_AUTOMATION_TESTS

#include "Misc/AutomationTest.h"

namespace RoadsOfJade
{
namespace
{
const FName China(TEXT("China"));
const FName Bow(TEXT("Bow"));

constexpr ECharacterJob Jobs[] = { ECharacterJob::Trader, ECharacterJob::Hunter, ECharacterJob::Thief };
constexpr EArmorProtection ArmorClasses[] = {
    EArmorProtection::Light, EArmorProtection::Medium, EArmorProtection::Heavy,
};
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
    FCharacterJobTest, "RoadsOfJade.Character.JobAndArmor",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FCharacterJobTest::RunTest(const FString& Parameters)
{
    TOptional<FCharacterProfile> Profile = FCharacterProfile::Create(China);
    if (!TestTrue(TEXT("China is playable"), Profile.IsSet()))
    {
        return false;
    }

    FCharacterProfile& Character = Profile.GetValue();
    const FName Strength(TEXT("FixtureStrength"));
    const FName Fire(TEXT("FixtureFire"));
    const FName Ice(TEXT("FixtureIce"));
    Character.Progress.Level = 29;
    Character.Progress.Experience = 12345;
    Character.Progress.Attributes.Add(Strength, 12);
    Character.Progress.WeaponMastery.Add(Bow, 8);
    Character.Progress.Elements.Add(Fire, 4);
    Character.Progress.Elements.Add(Ice, 5);
    TestTrue(TEXT("A China character can equip a bow"), Character.TryEquipWeapon(Bow));

    for (const ECharacterJob Job : Jobs)
    {
        TestFalse(TEXT("Job selection is locked at 29"), Character.TrySelectJob(Job));
        TestTrue(TEXT("A rejected selection preserves the unassigned job"), Character.GetJob() == ECharacterJob::None);
    }

    Character.Progress.Level = 30;
    for (const EArmorProtection Armor : ArmorClasses)
    {
        TestTrue(TEXT("The same bow user can equip this protection class"), Character.TryEquipArmor(Armor));
        for (const ECharacterJob Job : Jobs)
        {
            TestTrue(TEXT("Job selection succeeds at 30"), Character.TrySelectJob(Job));
            TestTrue(TEXT("The selected job is stored"), Character.GetJob() == Job);
            TestEqual(TEXT("Origin is preserved"), Character.GetOrigin(), China);
            TestEqual(TEXT("Level is preserved"), Character.Progress.Level, 30);
            TestEqual(TEXT("Experience is preserved"), Character.Progress.Experience, int64{12345});
            TestEqual(TEXT("Weapon is preserved"), Character.GetWeapon(), Bow);
            TestTrue(TEXT("Armor is preserved"), Character.GetArmor() == TOptional<EArmorProtection>(Armor));
            TestEqual(TEXT("Attribute count is preserved"), Character.Progress.Attributes.Num(), 1);
            TestEqual(TEXT("Strength is preserved"), Character.Progress.Attributes.FindRef(Strength), 12);
            TestEqual(TEXT("Mastery count is preserved"), Character.Progress.WeaponMastery.Num(), 1);
            TestEqual(TEXT("Bow mastery is preserved"), Character.Progress.WeaponMastery.FindRef(Bow), 8);
            TestEqual(TEXT("Element count is preserved"), Character.Progress.Elements.Num(), 2);
            TestEqual(TEXT("First element is preserved"), Character.Progress.Elements.FindRef(Fire), 4);
            TestEqual(TEXT("Second element is preserved"), Character.Progress.Elements.FindRef(Ice), 5);
        }
    }

    TestFalse(TEXT("Unknown jobs are rejected"), Character.TrySelectJob(static_cast<ECharacterJob>(255)));
    TestTrue(TEXT("A rejected selection keeps the previous job"), Character.GetJob() == ECharacterJob::Thief);
    TestFalse(TEXT("Unknown armor classes are rejected"), Character.TryEquipArmor(static_cast<EArmorProtection>(255)));
    TestTrue(TEXT("A rejected armor change keeps heavy protection"),
        Character.GetArmor() == TOptional<EArmorProtection>(EArmorProtection::Heavy));
    return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
    FCharacterOriginTest, "RoadsOfJade.Character.OriginWeaponPool",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FCharacterOriginTest::RunTest(const FString& Parameters)
{
    const FCharacterRules& LaunchRules = GetLaunchCharacterRules();
    const FName FutureOrigin(TEXT("FixtureFutureOrigin"));
    const FName FutureWeapon(TEXT("FixtureFutureWeapon"));
    const FName Hengdao(TEXT("Hengdao"));

    int32 PlayableCount = 0;
    for (const FOriginDefinition& Origin : LaunchRules.Origins)
    {
        PlayableCount += Origin.bPlayable ? 1 : 0;
    }
    TestEqual(TEXT("Exactly one origin is playable in the launch data"), PlayableCount, 1);
    TestFalse(TEXT("Unknown origins cannot create a character"), FCharacterProfile::Create(FutureOrigin).IsSet());

    FCharacterRules ExtendedRules = LaunchRules;
    ExtendedRules.Origins.Add({ FutureOrigin, false, { FutureWeapon } });

    const FOriginDefinition* Definition = ExtendedRules.FindOrigin(FutureOrigin);
    if (TestNotNull(TEXT("The additional row resolves by ID"), Definition))
    {
        TestTrue(TEXT("The row has its own weapon pool"), Definition->Weapons.Contains(FutureWeapon));
        TestFalse(TEXT("The additional row does not inherit the China pool"), Definition->Weapons.Contains(Bow));
    }
    TestFalse(TEXT("A non-playable origin cannot create a character"),
        FCharacterProfile::Create(FutureOrigin, ExtendedRules).IsSet());

    TOptional<FCharacterProfile> Profile = FCharacterProfile::Create(China, ExtendedRules);
    if (!TestTrue(TEXT("China remains playable with the additional row"), Profile.IsSet()))
    {
        return false;
    }

    TestTrue(TEXT("China can equip a bow"), Profile->TryEquipWeapon(Bow, ExtendedRules));
    TestTrue(TEXT("China can equip a hengdao"), Profile->TryEquipWeapon(Hengdao, ExtendedRules));
    TestFalse(TEXT("China cannot equip a weapon from the additional row"),
        Profile->TryEquipWeapon(FutureWeapon, ExtendedRules));
    TestEqual(TEXT("A rejected weapon change keeps the equipped weapon"), Profile->GetWeapon(), Hengdao);
    TestNull(TEXT("Launch data contains no fixture row"), LaunchRules.FindOrigin(FutureOrigin));
    return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
    FCharacterCityTest, "RoadsOfJade.Character.CityRecommendations",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FCharacterCityTest::RunTest(const FString& Parameters)
{
    const FCharacterRules& Rules = GetLaunchCharacterRules();
    const TOptional<FCharacterProfile> Profile = FCharacterProfile::Create(China);
    if (!TestTrue(TEXT("The new character is available"), Profile.IsSet()))
    {
        return false;
    }

    const FCityDefinition* Huayin = Rules.FindTravelDestination(FName(TEXT("Huayin")));
    const FCityDefinition* Huazhou = Rules.FindTravelDestination(FName(TEXT("Huazhou")));
    const FCityDefinition* Changan = Rules.FindTravelDestination(FName(TEXT("Changan")));
    if (TestNotNull(TEXT("Huayin is open to a new character"), Huayin))
    {
        TestEqual(TEXT("Huayin is suitable for a new character"), Huayin->RecommendedLevel, Profile->Progress.Level);
    }
    if (TestNotNull(TEXT("Huazhou is open before its recommendation"), Huazhou))
    {
        TestEqual(TEXT("Huazhou recommendation"), Huazhou->RecommendedLevel, 30);
        TestTrue(TEXT("The new character is below the Huazhou recommendation"),
            Profile->Progress.Level < Huazhou->RecommendedLevel);
    }
    if (TestNotNull(TEXT("Chang'an is open before its recommendation"), Changan))
    {
        TestEqual(TEXT("Chang'an recommendation"), Changan->RecommendedLevel, 55);
        TestTrue(TEXT("The new character is below the Chang'an recommendation"),
            Profile->Progress.Level < Changan->RecommendedLevel);
    }
    return true;
}
}

#endif
