#pragma once

#include "Containers/Array.h"
#include "UObject/NameTypes.h"

namespace RoadsOfJade
{
enum class ECharacterJob : uint8
{
    None,
    Trader,
    Hunter,
    Thief,
};

struct FOriginDefinition
{
    FName Id;
    bool bPlayable;
    TArray<FName> Weapons;
};

struct FCityDefinition
{
    FName Id;
    // Guidance for nearby content. Every city in the launch route is open to travel.
    int32 RecommendedLevel;
};

struct FCharacterRules
{
    TArray<FOriginDefinition> Origins;
    TArray<ECharacterJob> SelectableJobs;
    int32 JobUnlockLevel;
    TArray<FCityDefinition> Cities;

    const FOriginDefinition* FindOrigin(FName Id) const;
    const FCityDefinition* FindTravelDestination(FName Id) const;
};

const FCharacterRules& GetLaunchCharacterRules();
}
