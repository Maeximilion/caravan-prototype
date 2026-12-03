#include "CharacterProfile.h"

namespace RoadsOfJade
{
TOptional<FCharacterProfile> FCharacterProfile::Create(const FName Origin, const FCharacterRules& Rules)
{
    const FOriginDefinition* Definition = Rules.FindOrigin(Origin);
    if (!Definition || !Definition->bPlayable)
    {
        return {};
    }
    return FCharacterProfile(Origin);
}

bool FCharacterProfile::TrySelectJob(const ECharacterJob NewJob, const FCharacterRules& Rules)
{
    if (Progress.Level < Rules.JobUnlockLevel || !Rules.SelectableJobs.Contains(NewJob))
    {
        return false;
    }

    Job = NewJob;
    return true;
}

bool FCharacterProfile::TryEquipWeapon(const FName NewWeapon, const FCharacterRules& Rules)
{
    const FOriginDefinition* Definition = Rules.FindOrigin(Origin);
    if (!Definition || !Definition->Weapons.Contains(NewWeapon))
    {
        return false;
    }

    Weapon = NewWeapon;
    return true;
}

bool FCharacterProfile::TryEquipArmor(const EArmorProtection NewArmor)
{
    switch (NewArmor)
    {
    case EArmorProtection::Light:
    case EArmorProtection::Medium:
    case EArmorProtection::Heavy:
        Armor = NewArmor;
        return true;
    default:
        return false;
    }
}
}
